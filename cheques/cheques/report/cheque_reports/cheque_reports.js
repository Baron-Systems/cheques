frappe.query_reports["Cheque Reports"] = {
	filters: [
		{ fieldname: "company", label: __("Company"), fieldtype: "Link", options: "Company", reqd: 1, default: frappe.defaults.get_user_default("Company") },
		{ fieldname: "cheque_no", label: __("Cheque No"), fieldtype: "Data" },
		{ fieldname: "cheque_type", label: __("Cheque Type"), fieldtype: "Select", options: "\nIncoming\nOutgoing" },
		{ fieldname: "status", label: __("Status"), fieldtype: "Data" },
		{ fieldname: "customer", label: __("Customer"), fieldtype: "Link", options: "Customer" },
		{ fieldname: "supplier", label: __("Supplier"), fieldtype: "Link", options: "Supplier" },
		{ fieldname: "endorsed_to_supplier", label: __("Endorsed To Supplier"), fieldtype: "Link", options: "Supplier" },
		{ fieldname: "bank_account", label: __("Bank Account"), fieldtype: "Link", options: "Account" },
		{ fieldname: "from_due_date", label: __("Due Date From"), fieldtype: "Date" },
		{ fieldname: "to_due_date", label: __("Due Date To"), fieldtype: "Date" },
		{ fieldname: "from_posting_date", label: __("Posting Date From"), fieldtype: "Date" },
		{ fieldname: "to_posting_date", label: __("Posting Date To"), fieldtype: "Date" },
		{ fieldname: "min_amount", label: __("Min Amount"), fieldtype: "Currency" },
		{ fieldname: "max_amount", label: __("Max Amount"), fieldtype: "Currency" },
		{ fieldname: "has_image", label: __("Has Image"), fieldtype: "Select", options: "\n1\n0" },
	],
};


