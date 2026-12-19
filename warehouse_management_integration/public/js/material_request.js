// Copyright (c) 2026, Angel and contributors
// For license information, please see license.txt

function apply_material_request_warehouse_query(frm) {
	// Filter Target/Item Warehouse based on Item Master Storage Locations permitted to the user.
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

function schedule_material_request_warehouse_query(frm) {
	apply_material_request_warehouse_query(frm);
	// Re-apply after other apps' refresh handlers (e.g. sabco) finish
	setTimeout(function () {
		apply_material_request_warehouse_query(frm);
	}, 0);
}

frappe.ui.form.on("Material Request", {
	setup: function (frm) {
		apply_material_request_warehouse_query(frm);
	},

	onload: function (frm) {
		apply_material_request_warehouse_query(frm);
	},

	refresh: function (frm) {
		schedule_material_request_warehouse_query(frm);
	},

	material_request_type: function (frm) {
		schedule_material_request_warehouse_query(frm);
	},
});

frappe.ui.form.on("Material Request Item", {
	item_code: function (frm, cdt, cdn) {
		let row = locals[cdt] && locals[cdt][cdn];
		if (!row || !row.item_code) return;

		if ((row.sales_order || row.production_plan) && row.warehouse) return;

		frappe.after_ajax(function () {
			let current_row = locals[cdt] && locals[cdt][cdn];
			if (!current_row || !current_row.item_code) return;
			if ((current_row.sales_order || current_row.production_plan) && current_row.warehouse) return;

			frappe.call({
				method: "warehouse_management_integration.api.item.get_item_default_storage_warehouse",
				args: {
					item_code: current_row.item_code,
					company: frm.doc.company,
					set_warehouse: frm.doc.set_warehouse || undefined,
					reference_doctype: frm.doc.doctype || undefined,
				},
				callback: function (r) {
					if (r && r.message && current_row.warehouse !== r.message) {
						frappe.model.set_value(cdt, cdn, "warehouse", r.message);
					}
				},
			});
		});
	},
});
