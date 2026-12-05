# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and Contributors
# License: GNU General Public License v3. See license.txt

import contextlib
import unittest
from unittest.mock import MagicMock, patch

import frappe

from webshop.webshop.api import make_payment_request


class FakeReferenceDocument:
	"""Minimal stand-in for the reference document (Sales Order/Sales Invoice)."""

	doctype = "Sales Order"
	name = "SO-TEST-0001"
	company = "_Test Company"
	currency = "EUR"
	owner = "customer@example.com"
	customer = "_Test Customer"
	customer_name = "_Test Customer"
	cost_center = None
	project = None
	party_account_currency = "EUR"

	def get(self, key, default=None):
		return getattr(self, key, default)


class TestMakePaymentRequest(unittest.TestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self._had_response = hasattr(frappe.local, "response")
		self._old_response = getattr(frappe.local, "response", None)
		frappe.local.response = frappe._dict()

	def tearDown(self):
		if self._had_response:
			frappe.local.response = self._old_response
		else:
			del frappe.local.response
		frappe.set_user("Administrator")

	@contextlib.contextmanager
	def _patched(self, existing_amounts, draft=None, pr=None):
		pr = pr or MagicMock(name="payment_request")
		ref_doc = FakeReferenceDocument()

		with contextlib.ExitStack() as stack:
			enter = stack.enter_context
			mocks = frappe._dict(
				pr=pr,
				ref_doc=ref_doc,
				new_doc=enter(patch("frappe.new_doc", return_value=pr)),
				get_doc=enter(patch("frappe.get_doc", return_value=pr)),
				db_get_value=enter(patch("frappe.db.get_value", return_value=draft)),
				db_set_value=enter(patch("frappe.db.set_value")),
				has_permission=enter(patch("frappe.has_permission", return_value=True)),
				has_website_permission=enter(
					patch("frappe.has_website_permission", return_value=True)
				),
				cancel=enter(patch("webshop.webshop.api.cancel_old_payment_requests")),
			)

			enter(patch("frappe.db.get_single_value", return_value=0))
			enter(patch("frappe.db.commit"))
			enter(
				patch(
					"webshop.webshop.api.get_gateway_details",
					return_value=frappe._dict(
						payment_account="Cash - TC",
						payment_gateway="PayPal",
						message="Pay now",
					),
				)
			)
			enter(patch("webshop.webshop.api.get_amount", return_value=25.85))
			enter(
				patch(
					"webshop.webshop.api.get_existing_payment_request_amount",
					side_effect=existing_amounts,
				)
			)
			enter(patch("webshop.webshop.api.get_accounting_dimensions", return_value=[]))
			enter(patch("webshop.webshop.api.get_party_account", return_value="Debtors - TC"))
			enter(patch("webshop.webshop.api.get_account_currency", return_value="EUR"))
			enter(patch("webshop.webshop.api.get_dummy_message", return_value="Pay now"))

			yield mocks

	def _call(self, ref_doc, order_type="Shopping Cart"):
		return make_payment_request(
			dt=ref_doc.doctype,
			dn=ref_doc.name,
			order_type=order_type,
			submit_doc=1,
			ref_doc=ref_doc,
		)

	def test_website_payment_cancels_old_request_with_ignore_permissions(self):
		with self._patched([25.85, 0]) as mocks:
			self._call(mocks.ref_doc)

		mocks.has_website_permission.assert_called_once_with(mocks.ref_doc)
		mocks.cancel.assert_called_once_with(
			"Sales Order", "SO-TEST-0001", ignore_permissions=True
		)
		mocks.new_doc.assert_called_once_with("Payment Request")
		mocks.get_doc.assert_not_called()
		mocks.pr.insert.assert_called_with(ignore_permissions=True)
		mocks.pr.submit.assert_called_once()
		self.assertEqual(frappe.local.response.get("type"), "redirect")

	def test_website_payment_does_not_reuse_draft_request(self):
		with self._patched([0], draft="ACC-PRQ-DRAFT-0001") as mocks:
			self._call(mocks.ref_doc)

		mocks.db_get_value.assert_not_called()
		mocks.get_doc.assert_not_called()
		mocks.new_doc.assert_called_once_with("Payment Request")

	def test_backoffice_payment_keeps_caller_permissions(self):
		with self._patched([10], draft="ACC-PRQ-DRAFT-0001") as mocks:
			self._call(mocks.ref_doc, order_type=None)

		mocks.cancel.assert_not_called()
		mocks.new_doc.assert_not_called()
		mocks.get_doc.assert_called_once_with("Payment Request", "ACC-PRQ-DRAFT-0001")
		mocks.has_permission.assert_any_call("Payment Request", "create", throw=True)
		mocks.has_permission.assert_any_call("Sales Order", "read", "SO-TEST-0001", throw=True)
