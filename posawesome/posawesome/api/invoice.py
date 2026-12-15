# Copyright (c) 2021, Youssef Restom and contributors
# For license information, please see license.txt


import frappe
from frappe import _
from frappe.model.mapper import get_mapped_doc
from frappe.utils import add_days, cint, flt

from posawesome.posawesome.api.utilities import get_company_domain  # Updated import
from posawesome.posawesome.doctype.delivery_charges.delivery_charges import (
    get_applicable_delivery_charges,
)
from posawesome.posawesome.doctype.pos_coupon.pos_coupon import update_coupon_code_count


def validate(doc, method):
    validate_shift(doc)
    set_patient(doc)
    auto_set_delivery_charges(doc)
    calc_delivery_charges(doc)
    calc_fbr_fee(doc)
    apply_tax_inclusive(doc)


def before_submit(doc, method):
    add_loyalty_point(doc)
    create_sales_order(doc)
    update_coupon(doc, "used")


def before_cancel(doc, method):
    update_coupon(doc, "cancelled")


def add_loyalty_point(invoice_doc):
    for offer in getattr(invoice_doc, "posa_offers", []):
        if offer.offer == "Loyalty Point":
            original_offer = frappe.get_doc("POS Offer", offer.offer_name)
            if original_offer.loyalty_points > 0:
                loyalty_program = frappe.get_value("Customer", invoice_doc.customer, "loyalty_program")
                if not loyalty_program:
                    loyalty_program = original_offer.loyalty_program
                doc = frappe.get_doc(
                    {
                        "doctype": "Loyalty Point Entry",
                        "loyalty_program": loyalty_program,
                        "loyalty_program_tier": original_offer.name,
                        "customer": invoice_doc.customer,
                        "invoice_type": "Sales Invoice",
                        "invoice": invoice_doc.name,
                        "loyalty_points": original_offer.loyalty_points,
                        "expiry_date": add_days(invoice_doc.posting_date, 10000),
                        "posting_date": invoice_doc.posting_date,
                        "company": invoice_doc.company,
                    }
                )
                doc.insert(ignore_permissions=True)


def create_sales_order(doc):
    if (
        getattr(doc, "posa_pos_opening_shift", None)
        and doc.pos_profile
        and doc.is_pos
        and getattr(doc, "posa_delivery_date", None)
        and not doc.update_stock
        and frappe.get_value("POS Profile", doc.pos_profile, "posa_allow_sales_order")
        # An invoice billed from a Sales Order is already linked to it
        and not any(item.get("sales_order") for item in doc.items)
    ):
        sales_order_doc = make_sales_order(doc.name)
        if sales_order_doc:
            sales_order_doc.posa_notes = getattr(doc, "posa_notes", None)
            sales_order_doc.flags.ignore_permissions = True
            sales_order_doc.flags.ignore_account_permission = True
            sales_order_doc.save()
            sales_order_doc.submit()
            url = frappe.utils.get_url_to_form(sales_order_doc.doctype, sales_order_doc.name)
            msgprint = f"Sales Order Created at <a href='{url}'>{sales_order_doc.name}</a>"
            frappe.msgprint(_(msgprint), title="Sales Order Created", indicator="green", alert=True)
            i = 0
            for item in sales_order_doc.items:
                doc.items[i].sales_order = sales_order_doc.name
                doc.items[i].so_detail = item.name
                i += 1


def make_sales_order(source_name, target_doc=None, ignore_permissions=True):
    def set_missing_values(source, target):
        target.ignore_pricing_rule = 1
        target.flags.ignore_permissions = ignore_permissions
        target.run_method("set_missing_values")
        target.run_method("calculate_taxes_and_totals")

    def update_item(obj, target, source_parent):
        target.stock_qty = flt(obj.qty) * flt(obj.conversion_factor)
        target.delivery_date = getattr(obj, "posa_delivery_date", None) or getattr(
            source_parent, "posa_delivery_date", None
        )

    doclist = get_mapped_doc(
        "Sales Invoice",
        source_name,
        {
            "Sales Invoice": {
                "doctype": "Sales Order",
            },
            "Sales Invoice Item": {
                "doctype": "Sales Order Item",
                "field_map": {
                    "cost_center": "cost_center",
                    "Warehouse": "warehouse",
                    "delivery_date": "posa_delivery_date",
                    "posa_notes": "posa_notes",
                },
                "postprocess": update_item,
            },
            "Sales Taxes and Charges": {
                "doctype": "Sales Taxes and Charges",
                "add_if_empty": True,
            },
            "Sales Team": {"doctype": "Sales Team", "add_if_empty": True},
            "Payment Schedule": {"doctype": "Payment Schedule", "add_if_empty": True},
        },
        target_doc,
        set_missing_values,
        ignore_permissions=ignore_permissions,
    )

    return doclist


def update_coupon(doc, transaction_type):
    for coupon in getattr(doc, "posa_coupons", []):
        if not coupon.applied:
            continue
        update_coupon_code_count(coupon.coupon, transaction_type)


def set_patient(doc):
    domain = get_company_domain(doc.company)
    if domain != "Healthcare":
        return
    patient_list = frappe.get_all("Patient", filters={"customer": doc.customer}, page_length=1)
    if len(patient_list) > 0:
        doc.patient = patient_list[0].name


def has_manual_delivery_rate(doc):
    """True when the cashier typed the delivery rate instead of using the default.

    A typed rate may be 0 (free delivery), so the rate alone cannot tell us.
    """
    return bool(doc.posa_delivery_charges and cint(doc.get("posa_manual_delivery_rate")))


def get_returnable_delivery_charges(doctype, invoice_name, exclude=None):
    """Return (charge, amount) of delivery charges still to reverse on a return.

    amount is the source invoice's delivery charge less what earlier submitted
    returns against it already reversed, so a charge is never reversed twice.
    """
    source = frappe.db.get_value(
        doctype, invoice_name, ["posa_delivery_charges", "posa_delivery_charges_rate"], as_dict=True
    )
    if not source or not source.posa_delivery_charges:
        return None, 0
    filters = {"return_against": invoice_name, "is_return": 1, "docstatus": 1}
    if exclude:
        filters["name"] = ["!=", exclude]
    reversed_rates = frappe.get_all(doctype, filters=filters, pluck="posa_delivery_charges_rate")
    remaining = abs(flt(source.posa_delivery_charges_rate)) - sum(abs(flt(r)) for r in reversed_rates)
    return source.posa_delivery_charges, max(remaining, 0)


def auto_set_delivery_charges(doc):
    if not doc.pos_profile:
        return
    if doc.is_return:
        # A return reverses the original invoice's charge (calc_delivery_charges); never pick a new one
        return
    if has_manual_delivery_rate(doc):
        return
    if not frappe.get_cached_value("POS Profile", doc.pos_profile, "posa_auto_set_delivery_charges"):
        return

    delivery_charges = get_applicable_delivery_charges(
        doc.company,
        doc.pos_profile,
        doc.customer,
        doc.shipping_address_name,
        doc.posa_delivery_charges,
        restrict=True,
    )

    if doc.posa_delivery_charges:
        if doc.posa_delivery_charges_rate:
            return
        else:
            if len(delivery_charges) > 0:
                doc.posa_delivery_charges_rate = delivery_charges[0].rate
    else:
        if len(delivery_charges) > 0:
            doc.posa_delivery_charges = delivery_charges[0].name
            doc.posa_delivery_charges_rate = delivery_charges[0].rate
        else:
            doc.posa_delivery_charges = None
            doc.posa_delivery_charges_rate = None


def calc_delivery_charges(doc):
    if not doc.pos_profile:
        return

    is_linked_return = bool(doc.is_return and doc.get("return_against"))
    if is_linked_return:
        # Reverse the original invoice's delivery charge with a minus sign
        charge, remaining = get_returnable_delivery_charges(
            doc.doctype, doc.return_against, exclude=None if doc.is_new() else doc.name
        )
        doc.posa_delivery_charges = charge if remaining else None
        doc.posa_delivery_charges_rate = -remaining if remaining else 0
        doc.posa_manual_delivery_rate = 0

    old_doc = None
    calculate_taxes_and_totals = False
    if not doc.is_new():
        old_doc = doc.get_doc_before_save()
        if not doc.posa_delivery_charges and not old_doc.posa_delivery_charges:
            return
    else:
        if not doc.posa_delivery_charges:
            return
    if not doc.posa_delivery_charges:
        doc.posa_delivery_charges_rate = 0
        doc.posa_manual_delivery_rate = 0

    charges_doc = None
    if doc.posa_delivery_charges:
        charges_doc = frappe.get_cached_doc("Delivery Charges", doc.posa_delivery_charges)
        if is_linked_return:
            # Taken from the original invoice above, already in the invoice currency.
            rate = flt(doc.posa_delivery_charges_rate)
        elif has_manual_delivery_rate(doc):
            # Typed by the cashier, so already in the invoice currency.
            rate = flt(doc.posa_delivery_charges_rate)
            if rate < 0 and not doc.is_return:
                frappe.throw(_("Delivery Charges Rate cannot be negative"))
        else:
            rate = charges_doc.default_rate
            charges_profile = next(
                (i for i in charges_doc.profiles if i.pos_profile == doc.pos_profile), None
            )
            if charges_profile:
                rate = charges_profile.rate
            rate = flt(rate) / (doc.conversion_rate or 1)
        if doc.is_return:
            # Every amount on a return is negative, delivery charges included
            rate = -abs(rate)
        doc.posa_delivery_charges_rate = flt(rate, doc.precision("posa_delivery_charges_rate"))

    if old_doc and old_doc.posa_delivery_charges:
        old_charges = next(
            (
                i
                for i in doc.taxes
                if i.charge_type == "Actual" and i.description == old_doc.posa_delivery_charges
            ),
            None,
        )
        if old_charges:
            doc.taxes.remove(old_charges)
            calculate_taxes_and_totals = True

    if doc.posa_delivery_charges:
        doc.append(
            "taxes",
            {
                "charge_type": "Actual",
                "description": doc.posa_delivery_charges,
                "tax_amount": doc.posa_delivery_charges_rate,
                "cost_center": charges_doc.cost_center,
                "account_head": charges_doc.shipping_account,
            },
        )
        calculate_taxes_and_totals = True

    if calculate_taxes_and_totals:
        doc.calculate_taxes_and_totals()


# Shown on the invoice tax table and on the POS receipt.
FBR_FEE_DESCRIPTION = "POS Service Fee"
FBR_FEE_ACCOUNT_FIELD = "custom_fbr_1_ruppe_gl_account"


def get_fbr_fee_settings(pos_profile):
    """Return (apply, rate, account) for the FBR fee on a POS Profile."""
    if not pos_profile:
        return 0, 0, None
    settings = frappe.get_cached_value(
        "POS Profile",
        pos_profile,
        ["posa_apply_fbr_fee", "posa_fbr_fee_rate", FBR_FEE_ACCOUNT_FIELD],
        as_dict=True,
    )
    if not settings or not settings.get("posa_apply_fbr_fee"):
        return 0, 0, None
    return (
        1,
        flt(settings.get("posa_fbr_fee_rate")),
        settings.get(FBR_FEE_ACCOUNT_FIELD),
    )


def calc_fbr_fee(doc):
    """Add the fixed FBR fee as the last Actual charge on the invoice.

    The fee only belongs on invoices raised against a POS Profile. Without one
    (e.g. a plain desk invoice, or the profile was cleared) any fee row that was
    carried over — by duplicating, mapping or an earlier save — is removed.
    """
    # get_fbr_fee_settings returns (0, 0, None) when there is no POS Profile,
    # so the removal branch below handles that case.
    apply_fee, rate, account = get_fbr_fee_settings(doc.pos_profile)

    # The cashier can waive the fee for a single invoice. Only an explicit 0
    # overrides the profile — an unset field keeps the profile's default.
    if apply_fee and doc.get("posa_apply_fbr_fee") is not None:
        if not cint(doc.get("posa_apply_fbr_fee")):
            apply_fee = 0

    existing = next(
        (
            i
            for i in doc.get("taxes", [])
            if i.charge_type == "Actual" and i.description == FBR_FEE_DESCRIPTION
        ),
        None,
    )

    # Returns carry the fee as a negative charge, like every other amount on
    # them, and it is reported to FBR that way.
    rate = -abs(rate) if doc.is_return else abs(rate)

    if not apply_fee or not rate:
        if existing:
            doc.taxes.remove(existing)
            doc.calculate_taxes_and_totals()
        return

    if not account:
        frappe.throw(
            _("Please set the FBR 1 Ruppe GL Account in POS Profile {0}").format(doc.pos_profile)
        )

    cost_center = frappe.get_cached_value("POS Profile", doc.pos_profile, "cost_center")
    if not cost_center:
        cost_center = frappe.get_cached_value("Company", doc.company, "cost_center")

    # The fee must always be the last row, so drop any existing one and
    # re-append it rather than updating it in place.
    if existing:
        unchanged = flt(existing.tax_amount) == flt(rate) and existing.account_head == account
        is_last = doc.taxes[-1] is existing
        if unchanged and is_last:
            return
        doc.taxes.remove(existing)

    doc.append(
        "taxes",
        {
            "charge_type": "Actual",
            "description": FBR_FEE_DESCRIPTION,
            "tax_amount": rate,
            "account_head": account,
            "cost_center": cost_center,
        },
    )

    # Renumber so the re-appended row shows last in the grid.
    for idx, row in enumerate(doc.taxes, start=1):
        row.idx = idx

    doc.calculate_taxes_and_totals()


def apply_tax_inclusive(doc):
    """Mark taxes as inclusive based on POS Profile setting."""
    if not doc.pos_profile:
        return
    try:
        tax_inclusive = frappe.get_cached_value("POS Profile", doc.pos_profile, "posa_tax_inclusive")
    except Exception:
        tax_inclusive = 0

    has_changes = False
    for tax in doc.get("taxes", []):
        if tax.charge_type == "Actual":
            if tax.included_in_print_rate:
                tax.included_in_print_rate = 0
                has_changes = True
        continue
        if tax_inclusive and not tax.included_in_print_rate:
            tax.included_in_print_rate = 1
            has_changes = True
        elif not tax_inclusive and tax.included_in_print_rate:
            tax.included_in_print_rate = 0
            has_changes = True
    if has_changes:
        doc.calculate_taxes_and_totals()


def validate_shift(doc):
    if doc.posa_pos_opening_shift and doc.pos_profile and doc.is_pos:
        # check if shift is open
        shift = frappe.get_cached_doc("POS Opening Shift", doc.posa_pos_opening_shift)
        if shift.status != "Open":
            frappe.throw(_("POS Shift {0} is not open").format(shift.name))
        # check if shift is for the same profile
        if shift.pos_profile != doc.pos_profile:
            frappe.throw(_("POS Opening Shift {0} is not for the same POS Profile").format(shift.name))
        # check if shift is for the same company
        if shift.company != doc.company:
            frappe.throw(_("POS Opening Shift {0} is not for the same company").format(shift.name))
