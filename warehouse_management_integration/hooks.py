app_name = "warehouse_management_integration"
app_title = "Warehouse Management Integration"
app_publisher = "Angel"
app_description = "Warehouse Management Integration for ERPNext"
app_email = "angel@sabcco.in"
app_license = "mit"

fixtures = [
	{
		"dt": "Custom Field",
		"filters": [
			["dt", "=", "Item"],
			[
				"fieldname",
				"in",
				[
					"custom_warehouse_tab",
					"custom_storage_locations_section",
					"custom_storage_locations",
					"custom_components_section",
					"custom_has_multiple_components",
					"custom_components",
				],
			],
		],
	}
]

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
# app_include_css = "/assets/warehouse_management_integration/css/warehouse_management_integration.css"
# app_include_js = "/assets/warehouse_management_integration/js/warehouse_management_integration.js"

# include js, css files in header of web template
# web_include_css = "/assets/warehouse_management_integration/css/warehouse_management_integration.css"
# web_include_js = "/assets/warehouse_management_integration/js/warehouse_management_integration.js"

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "warehouse_management_integration/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# page_js = {"page" : "public/js/file.js"}

# include js in doctype views
doctype_js = {
	"Item": "public/js/item.js",
	"Material Request": "public/js/material_request.js",
	"Purchase Order": "public/js/purchase_order.js",
	"Purchase Receipt": "public/js/purchase_receipt.js",
	"Quotation": "public/js/selling_warehouse.js",
	"Sales Order": "public/js/selling_warehouse.js",
	"Sales Invoice": "public/js/selling_warehouse.js",
	"Stock Entry": "public/js/stock_entry.js",
}
# doctype_list_js = {"doctype" : "public/js/doctype_list.js"}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

# Svg Icons
# ------------------
# include app icons in desk
# app_include_icons = "warehouse_management_integration/public/icons.svg"

# Home Pages
# ----------

# application home page (will override Website Settings)
# home_page = "login"

# website user home page (by Role)
# role_home_page = {
# 	"Role": "home_page"
# }

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# Jinja
# ----------

# add methods and filters to jinja environment
# jinja = {
# 	"methods": "warehouse_management_integration.utils.jinja_methods",
# 	"filters": "warehouse_management_integration.utils.jinja_filters"
# }

# Installation
# ------------

# before_install = "warehouse_management_integration.install.before_install"
after_install = "warehouse_management_integration.setup.setup_custom_fields"
after_migrate = "warehouse_management_integration.setup.setup_custom_fields"

# Uninstallation
# ------------

# before_uninstall = "warehouse_management_integration.uninstall.before_uninstall"
# after_uninstall = "warehouse_management_integration.uninstall.after_uninstall"

# Integration Setup
# ------------------
# To set up dependencies/integrations with other apps
# Name of the app being installed is passed as an argument

# before_app_install = "warehouse_management_integration.utils.before_app_install"
# after_app_install = "warehouse_management_integration.utils.after_app_install"

# Integration Cleanup
# -------------------
# To clean up dependencies/integrations with other apps
# Name of the app being uninstalled is passed as an argument

# before_app_uninstall = "warehouse_management_integration.utils.before_app_uninstall"
# after_app_uninstall = "warehouse_management_integration.utils.after_app_uninstall"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "warehouse_management_integration.notifications.get_notification_config"

# Awesome Bar
# -----------
# Extra search results: list of dicts with label, description, route, index.
# route: ["List", "ToDo"], "/desk/docs/some/page", or "https://example.com"
# awesomebar_search = ["warehouse_management_integration.search.awesomebar_results"]

# Permissions
# -----------
# Permissions evaluated in scripted ways

# permission_query_conditions = {
# 	"Event": "frappe.desk.doctype.event.event.get_permission_query_conditions",
# }
#
# has_permission = {
# 	"Event": "frappe.desk.doctype.event.event.has_permission",
# }

# DocType Class
# ---------------
# Override standard doctype classes

# override_doctype_class = {
# 	"ToDo": "custom_app.overrides.CustomToDo"
# }

# Document Events
# ---------------
# Hook on document methods and events

doc_events = {
	"Item": {
		"onload": "warehouse_management_integration.setup.ensure_custom_fields",
		"validate": [
			"warehouse_management_integration.api.item.validate_item_warehouses",
			"warehouse_management_integration.api.item.validate_item_components",
		],
	},
	"Material Request": {
		"before_validate": "warehouse_management_integration.api.purchase_order.set_material_request_storage_locations",
	},
	"Purchase Order": {
		"validate": "warehouse_management_integration.api.purchase_order.set_purchase_order_storage_locations",
	},
	"Purchase Receipt": {
		"onload": "warehouse_management_integration.setup.ensure_custom_fields",
		"before_validate": "warehouse_management_integration.api.purchase_order.set_purchase_receipt_storage_locations",
		"validate": "warehouse_management_integration.api.recheck.sync_pr_recheck_items_on_save",
	},
	"Quotation": {
		"before_validate": "warehouse_management_integration.api.selling.set_selling_storage_locations",
	},
	"Sales Order": {
		"before_validate": "warehouse_management_integration.api.selling.set_selling_storage_locations",
	},
	"Sales Invoice": {
		"before_validate": "warehouse_management_integration.api.selling.set_selling_storage_locations",
	},
	"Stock Entry": {
		"before_submit": "warehouse_management_integration.warehouse_management_integration.doctype.internal_material_transfer.internal_material_transfer.release_reserved_stock_for_stock_entry",
		"on_submit": "warehouse_management_integration.warehouse_management_integration.doctype.internal_material_transfer.internal_material_transfer.sync_imt_on_stock_entry_submit",
		"on_cancel": "warehouse_management_integration.warehouse_management_integration.doctype.internal_material_transfer.internal_material_transfer.sync_imt_on_stock_entry_cancel",
		"on_trash": "warehouse_management_integration.warehouse_management_integration.doctype.internal_material_transfer.internal_material_transfer.sync_imt_on_stock_entry_cancel",
	},
}

# Scheduled Tasks
# ---------------

# scheduler_events = {
# 	"all": [
# 		"warehouse_management_integration.tasks.all"
# 	],
# 	"daily": [
# 		"warehouse_management_integration.tasks.daily"
# 	],
# 	"hourly": [
# 		"warehouse_management_integration.tasks.hourly"
# 	],
# 	"weekly": [
# 		"warehouse_management_integration.tasks.weekly"
# 	],
# 	"monthly": [
# 		"warehouse_management_integration.tasks.monthly"
# 	],
# }

# Testing
# -------

# before_tests = "warehouse_management_integration.install.before_tests"

# Overriding Methods
# ------------------------------
#
override_whitelisted_methods = {
	"erpnext.stock.doctype.stock_entry.stock_entry.make_stock_in_entry": "warehouse_management_integration.warehouse_management_integration.doctype.internal_material_transfer.internal_material_transfer.make_stock_in_entry"
}
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
# 	"Task": "warehouse_management_integration.task.get_dashboard_data"
# }

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]

# Ignore links to specified DocTypes when deleting documents
# -----------------------------------------------------------

ignore_links_on_delete = ["Internal Material Transfer"]

# Request Events
# ----------------
# before_request = ["warehouse_management_integration.utils.before_request"]
# after_request = ["warehouse_management_integration.utils.after_request"]

# Job Events
# ----------
# before_job = ["warehouse_management_integration.utils.before_job"]
# after_job = ["warehouse_management_integration.utils.after_job"]

# User Data Protection
# --------------------

# user_data_fields = [
# 	{
# 		"doctype": "{doctype_1}",
# 		"filter_by": "{filter_by}",
# 		"redact_fields": ["{field_1}", "{field_2}"],
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_2}",
# 		"filter_by": "{filter_by}",
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_3}",
# 		"strict": False,
# 	},
# 	{
# 		"doctype": "{doctype_4}"
# 	}
# ]

# Authentication and authorization
# --------------------------------

# auth_hooks = [
# 	"warehouse_management_integration.auth.validate"
# ]

# Automatically update python controller files with type annotations for this app.
# export_python_type_annotations = True

# default_log_clearing_doctypes = {
# 	"Logging DocType Name": 30  # days to retain logs
# }

# Translation
# ------------
# List of apps whose translatable strings should be excluded from this app's translations.
# ignore_translatable_strings_from = []
