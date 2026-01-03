frappe.ui.form.on("Cheque Operations", {
	cheque(frm) {
		if (!frm.doc.cheque) return;
		frappe.call({
			method: "cheques.cheques.doctype.cheque_operations.cheque_operations.get_allowed_operation_types",
			args: {
				company: frm.doc.company,
				cheque: frm.doc.cheque,
			},
			callback(r) {
				const ops = (r.message || []).join("\n");
				frm.set_df_property("operation_type", "options", "\n" + ops);
				frm.refresh_field("operation_type");
			},
		});
	},
});


