# Copyright (c) 2020, Youssef Restom and contributors
# For license information, please see license.txt

import json
import re

import frappe
from erpnext.accounts.party import get_party_account
from erpnext.selling.doctype.sales_order.sales_order import make_sales_invoice
from frappe.utils import cint, getdate, nowdate

from posawesome.posawesome.api.payment_entry import create_payment_entry


def _payment_entry_job(order_name, payments):
    """Background task to create payment entries."""
    so_doc = frappe.get_doc("Sales Order", order_name)
    _create_payment_entries(so_doc, payments)


ORDER_SORT_FIELDS = ("customer_name", "transaction_date", "name")
MAX_ORDERS_PER_PAGE = 100


@frappe.whitelist()
def search_orders(company, currency, order_name=None, start=0, page_length=50, sort_by=None, sort_desc=0):
    """Return one page of unbilled Sales Orders as {"orders": [...], "has_more": bool}.

    order_name is matched against the order ID and the customer, or the date when
    it is a full date. page_length 0 means all orders. Only the list columns are sent: a site can have 100,000+
    orders, so the one the cashier picks is loaded by get_order().
    """
    filters = {
        "billing_status": ["in", ["Not Billed", "Partly Billed"]],
        "docstatus": 1,
        "company": company,
        "currency": currency,
    }

    or_filters = []
    words = (order_name or "").split()
    if words:
        pattern = "%" + "%".join(words) + "%"
        or_filters = [[field, "like", pattern] for field in ("name", "customer", "customer_name")]
        if len(words) == 1 and re.fullmatch(r"\d{4}-\d{2}-\d{2}", words[0]):
            try:
                or_filters.append(["transaction_date", "=", str(getdate(words[0]))])
            except Exception:
                # Not a real date (e.g. 2026-13-45), so only search the text
                pass

    # name keeps the order fixed between pages when the first column is equal
    direction = "desc" if cint(sort_desc) else "asc"
    sort_field = sort_by if sort_by in ORDER_SORT_FIELDS else "customer"
    order_by = f"{sort_field} {direction}"
    if sort_field != "name":
        order_by += ", name asc"

    page_length = min(max(cint(page_length), 0), MAX_ORDERS_PER_PAGE)
    start = max(cint(start), 0) if page_length else 0
    # One extra row tells us if there is a next page, without counting every order
    orders = frappe.get_list(
        "Sales Order",
        filters=filters,
        or_filters=or_filters,
        fields=["name", "customer", "customer_name", "transaction_date", "grand_total", "currency"],
        limit_start=start,
        limit_page_length=page_length + 1 if page_length else 0,
        order_by=order_by,
    )
    if not page_length:
        return {"orders": orders, "has_more": False}
    return {"orders": orders[:page_length], "has_more": len(orders) > page_length}


@frappe.whitelist()
def get_order(order_name):
    """Return one complete Sales Order, including its items."""
    order = frappe.get_doc("Sales Order", order_name)
    order.check_permission("read")
    return order


def _map_delivery_dates(data):
    """Ensure mandatory delivery_date fields are populated."""

    def parse_date(value):
        if not value:
            return None
        try:
            return str(getdate(value))
        except Exception:
            return None

    # Map order level delivery date
    if not data.get("delivery_date") and data.get("posa_delivery_date"):
        parsed = parse_date(data.get("posa_delivery_date"))
        if parsed:
            data["delivery_date"] = parsed

    # Map item level delivery dates
    for item in data.get("items", []):
        if not item.get("delivery_date"):
            delivery = item.get("posa_delivery_date") or data.get("delivery_date")
            parsed = parse_date(delivery)
            if parsed:
                item["delivery_date"] = parsed


@frappe.whitelist()
def update_sales_order(data):
    """Create or update a Sales Order document."""
    data = json.loads(data)
    _map_delivery_dates(data)
    if data.get("name") and frappe.db.exists("Sales Order", data.get("name")):
        so_doc = frappe.get_doc("Sales Order", data.get("name"))
        so_doc.update(data)
    else:
        so_doc = frappe.get_doc(data)

    so_doc.flags.ignore_permissions = True
    frappe.flags.ignore_account_permission = True
    so_doc.docstatus = 0
    so_doc.save()
    return so_doc


def _create_payment_entries(so_doc, payments):
    """Create payment entries referencing the sales order."""
    for pay in payments or []:
        if not pay.get("amount"):
            continue

        # Create payment entry using helper to ensure exchange rates are set
        pe = create_payment_entry(
            company=so_doc.company,
            customer=so_doc.customer,
            amount=pay.get("amount"),
            currency=pay.get("currency") or so_doc.currency,
            mode_of_payment=pay.get("mode_of_payment"),
            reference_no=so_doc.get("posa_pos_opening_shift"),
            reference_date=nowdate(),
            posting_date=nowdate(),
            submit=0,
        )

        # Link payment entry to the sales order
        pe.append(
            "references",
            {
                "allocated_amount": pay.get("amount"),
                "reference_doctype": "Sales Order",
                "reference_name": so_doc.name,
            },
        )

        pe.flags.ignore_permissions = True
        frappe.flags.ignore_account_permission = True
        pe.save()
        pe.submit()


@frappe.whitelist()
def submit_sales_order(order):
    """Submit sales order and create payment entries."""
    order = json.loads(order)
    _map_delivery_dates(order)
    if order.get("name") and frappe.db.exists("Sales Order", order.get("name")):
        so_doc = frappe.get_doc("Sales Order", order.get("name"))
        so_doc.update(order)
    else:
        so_doc = frappe.get_doc(order)

    payments = order.get("payments")

    so_doc.flags.ignore_permissions = True
    frappe.flags.ignore_account_permission = True
    so_doc.save()
    so_doc.submit()

    if payments:
        frappe.enqueue(
            "posawesome.posawesome.api.sales_orders._payment_entry_job",
            queue="short",
            order_name=so_doc.name,
            payments=payments,
        )

    # Payment entries run in the background to speed up checkout

    return {"name": so_doc.name, "status": so_doc.docstatus}
