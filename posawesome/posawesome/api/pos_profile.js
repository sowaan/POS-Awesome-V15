// Copyright (c) 20201 Youssef Restom and contributors
// For license information, please see license.txt

frappe.ui.form.on("POS Profile", {
	setup: function (frm) {
		frm.set_query("posa_cash_mode_of_payment", function (doc) {
			return {
				filters: { type: "Cash" },
			};
		});

		frappe.call({
			method: "posawesome.posawesome.api.utilities.get_language_options",
			callback: function (r) {
				if (!r.exc) {
					frm.fields_dict["posa_language"].df.options = r.message;
					frm.refresh_field("posa_language");
				}
			},
		});
	},
	refresh: function(frm) {
		frm.set_query("print_format", function() {
			return {
				filters: [
					["doc_type", "in", ["POS Invoice", "Sales Invoice"]]
				]
			};
		});
		// Only ledger accounts of this profile's company
		frm.set_query("custom_fbr_1_ruppe_gl_account", function() {
			return {
				filters: { company: frm.doc.company, is_group: 0, disabled: 0 },
			};
		});
		frm.set_query("posa_offline_print_format", function() {
			return {
				filters: [
					["doc_type", "in", ["POS Invoice", "Sales Invoice"]]
				]
			};
		});
	},
});
