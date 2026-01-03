// Minimal UX helpers: clear irrelevant fields when entry_type changes

frappe.ui.form.on("Cheque Entry", {
	entry_type(frm) {
		const t = frm.doc.entry_type;
		if (t === "Receive Incoming Cheque") {
			frm.set_value("supplier", null);
			frm.set_value("endorse_supplier", null);
			frm.set_value("issue_cheque_lines", []);
			frm.set_value("endorse_pick_list", []);
		} else if (t === "Issue Outgoing Cheque") {
			frm.set_value("customer", null);
			frm.set_value("endorse_supplier", null);
			frm.set_value("invoice_allocations", []);
			frm.set_value("cheque_lines", []);
			frm.set_value("endorse_pick_list", []);
		} else if (t === "Endorse Existing Incoming Cheques") {
			frm.set_value("customer", null);
			frm.set_value("supplier", null);
			frm.set_value("invoice_allocations", []);
			frm.set_value("cheque_lines", []);
			frm.set_value("issue_cheque_lines", []);
		}
	},
	customer(frm) {
		// Reset allocations when customer changes to avoid cross-customer references
		if (frm.doc.entry_type === "Receive Incoming Cheque") {
			frm.set_value("invoice_allocations", []);
			frm.set_value("sales_invoice", null);
		}
	},
	refresh(frm) {
		// Endorsement pick filter (UX only; server enforces again)
		if (frm.fields_dict.endorse_pick_list) {
			frm.set_query("cheque", "endorse_pick_list", function () {
				return {
					filters: {
						company: frm.doc.company,
						cheque_type: "Incoming",
						status: "In Safe",
					},
				};
			});
		}

		frm.set_query("sales_invoice", function () {
			return { filters: { customer: frm.doc.customer, docstatus: 1 } };
		});
		if (frm.fields_dict.invoice_allocations) {
			frm.set_query("sales_invoice", "invoice_allocations", function () {
				return { filters: { customer: frm.doc.customer, docstatus: 1 } };
			});
		}
		frm.set_query("purchase_invoice", function () {
			return { filters: { supplier: frm.doc.supplier, docstatus: 1 } };
		});
	},
});


