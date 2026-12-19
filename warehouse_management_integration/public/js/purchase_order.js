// Copyright (c) 2026, Angel and contributors
// For license information, please see license.txt

function apply_item_warehouse_query(frm) {
	// Filter Target Warehouse based on the Item Master's Warehouse tab (Storage Locations).
	// Must run in onload/refresh so it overrides ERPNext StockController.onload().
	frm.set_query("warehouse", "items", function (doc, cdt, cdn) {
		let row = (locals[cdt] && locals[cdt][cdn]) || (cdt && cdn ? frappe.get_doc(cdt, cdn) : null);
		return {
			query: "warehouse_management_integration.api.item.get_item_warehouses_query",
			filters: {
				item_code: row ? row.item_code : "",
				company: (doc && doc.company) || frm.doc.company || undefined,
				set_warehouse: (doc && doc.set_warehouse) || frm.doc.set_warehouse || undefined,
				doctype: (doc && doc.doctype) || frm.doc.doctype || undefined,
			},
		};
	});
}

frappe.ui.form.on("Purchase Order", {
	setup: function (frm) {
		apply_item_warehouse_query(frm);
	},

	onload: function (frm) {
		apply_item_warehouse_query(frm);
	},

	refresh: function (frm) {
		apply_item_warehouse_query(frm);

		if (frm.doc.docstatus !== 0 || !frm.doc.items || !frm.doc.items.length) {
			return;
		}

		// When mapped from Sales Order, immediately override Target Warehouse with Item Master's default storage bin
		const soRows = frm.doc.items.filter(function (row) {
			return row.item_code && row.__islocal && (row.sales_order || row.sales_order_item) && !row.__wmi_so_overridden;
		});

		if (!soRows.length) return;

		if (frm.is_new() && frm.doc.set_warehouse && !frm.doc.__wmi_so_cleared) {
			frm.doc.set_warehouse = "";
			frm.doc.__wmi_so_cleared = true;
			frm.refresh_field("set_warehouse");
		}

		soRows.forEach(function (row) {
			row.__wmi_so_overridden = true;
			frappe.call({
				method: "warehouse_management_integration.api.item.get_item_default_storage_warehouse",
				args: {
					item_code: row.item_code,
					company: frm.doc.company,
					set_warehouse: frm.doc.set_warehouse || undefined,
					reference_doctype: frm.doc.doctype || undefined,
				},
				callback: function (r) {
					if (r && r.message && row.warehouse !== r.message) {
						frappe.model.set_value(row.doctype, row.name, "warehouse", r.message);
					}
				},
			});
		});
	},
});

frappe.ui.form.on("Purchase Order Item", {
	item_code: function (frm, cdt, cdn) {
		let row = locals[cdt][cdn];
		if (!row.item_code) return;

		// Use frappe.after_ajax to ensure standard get_item_details has completed,
		// then apply the Item Master's configured Storage Location based on priority.
		frappe.after_ajax(function () {
			frappe.call({
				method: "warehouse_management_integration.api.item.get_item_default_storage_warehouse",
				args: {
					item_code: row.item_code,
					company: frm.doc.company,
					set_warehouse: frm.doc.set_warehouse || undefined,
					reference_doctype: frm.doc.doctype || undefined,
				},
				callback: function (r) {
					if (r && r.message) {
						frappe.model.set_value(cdt, cdn, "warehouse", r.message);
					}
				},
			});
		});
	},
});
