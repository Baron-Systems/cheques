from __future__ import annotations

from frappe.model.document import Document

from cheques.cheques.cheque_management.utils import CompanyChequeAccounts, ensure_account_types_for_settings


class ChequeSettings(Document):
	def validate(self):
		accounts = CompanyChequeAccounts(
			incoming_safe_account=self.incoming_safe_account,
			under_collection_account=self.under_collection_account,
			outgoing_pdc_account=self.outgoing_pdc_account,
			default_cash_account=self.default_cash_account,
			default_bank_account=self.default_bank_account,
		)
		ensure_account_types_for_settings(self.company, accounts)


