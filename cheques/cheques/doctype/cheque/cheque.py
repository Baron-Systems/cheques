from __future__ import annotations

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt, now_datetime


def has_permission(doc=None, ptype=None, user=None):
	"""Hard server-side lock: no create/write/delete via API for any user."""
	if ptype in {"create", "write", "delete", "cancel", "submit", "amend"}:
		return False
	return True


class Cheque(Document):
	def validate(self):
		# computed fields
		self.collected_amount = flt(self.collected_amount)
		self.endorsement_supplier_paid_amount = flt(getattr(self, "endorsement_supplier_paid_amount", 0))
		self.remaining_amount = flt(self.amount) - flt(self.collected_amount)
		self.endorsement_supplier_remaining_amount = flt(self.amount) - flt(
			self.endorsement_supplier_paid_amount
		)
		if self.remaining_amount < 0:
			frappe.throw(_("Collected Amount cannot exceed Cheque Amount."))
		if self.endorsement_supplier_remaining_amount < 0:
			frappe.throw(_("Supplier Paid Amount cannot exceed Cheque Amount."))

		# Read-only enforcement (server-side)
		if self.is_new():
			if not getattr(self.flags, "created_by_cheque_entry", False):
				frappe.throw(_("Cheques cannot be created directly. Use Cheque Entry."))
		else:
			if not getattr(self.flags, "updated_by_system", False):
				frappe.throw(_("Cheques cannot be edited directly. Use Cheque Operations."))

	def add_action_log(self, action: str, journal_entry: str | None = None, notes: str | None = None):
		self.append(
			"action_log",
			{
				"datetime": now_datetime(),
				"action": action,
				"user": frappe.session.user,
				"journal_entry": journal_entry,
				"notes": notes,
			},
		)


