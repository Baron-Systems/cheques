"""
Cheque Management (ERPNext) - custom cheque lifecycle with Journal Entry only.

Non-negotiables enforced:
- No Payment Entry integration.
- No modification to ERPNext core posting engine.
- Cheque register is read-only (created only via Cheque Entry).
- Status transitions only via Cheque Entry (endorse) and Cheque Operations.
"""


