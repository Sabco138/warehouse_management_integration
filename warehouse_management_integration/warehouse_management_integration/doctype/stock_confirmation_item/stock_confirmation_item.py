# Copyright (c) 2026, Angel and contributors
# For license information, please see license.txt

from frappe.model.document import Document
from frappe.utils import flt


class StockConfirmationItem(Document):
	@property
	def qty(self):
		return flt(self.get("qty")) or flt(self.get("confirmed_qty")) or flt(self.get("received_qty"))

	@qty.setter
	def qty(self, value):
		self.set("qty", flt(value))

	@property
	def custom_target_location(self):
		return self.get("target_warehouse")

	@custom_target_location.setter
	def custom_target_location(self, value):
		self.set("target_warehouse", value)
