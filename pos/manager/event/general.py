"""
SaleFlex.PyPOS - Point of Sale Application
Copyright (C) 2025-2026 Mousavi.Tech

This program is free software: you can redistribute it and/or modify
it under the terms of the GNU Affero General Public License as published by
the Free Software Foundation, either version 3 of the License, or
(at your option) any later version.

This program is distributed in the hope that it will be useful,
but WITHOUT ANY WARRANTY; without even the implied warranty of
MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
GNU Affero General Public License for more details.

You should have received a copy of the GNU Affero General Public License
along with this program.  If not, see <https://www.gnu.org/licenses/>.
"""

from datetime import datetime, time
from decimal import Decimal, InvalidOperation
from uuid import UUID

from data_layer.enums import FormName, ControlName



from core.logger import get_logger

logger = get_logger(__name__)

class GeneralEvent:
    """
    General Event Handler for basic POS application operations.
    
    This class handles fundamental application events that are not specific
    to sales, payments, or configuration. It includes:
    - Application lifecycle (exit, login, logout)
    - Navigation and form management
    - Menu operations
    - Basic UI interactions
    
    All methods follow the pattern of returning True on success, False on failure,
    and handle authentication checks where appropriate.
    """
    
    def show_form(self, form_name: str) -> bool:
        """
        Navigate the main window to a form by its database name (e.g. FormName.CLOSURE.name).
        """
        try:
            self.interface.redraw(form_name=form_name)
            return True
        except Exception as e:
            logger.error("show_form failed for %s: %s", form_name, e)
            return False
    
    # ==================== APPLICATION LIFECYCLE EVENTS ====================
    
    def _exit_application_event(self):
        """
        Handle application exit event.
        
        Terminates the Qt application gracefully.
        
        Returns:
            None: Method doesn't return as application exits
        """
        self.app.quit()

    def _login_event(self, key=None):
        """
        Handle user login authentication.
        
        Validates user credentials from combobox or textbox inputs, checks against
        pos_data cache (loaded at startup to minimize disk I/O), creates admin user
        if needed, and transitions to menu form on success.
        
        Supports two input methods:
        - COMBOBOX (CASHIER_NAME_LIST): Select from cashier list (preferred - less touch screen use)
        - TEXTBOX (user_name): Manual username entry (fallback)
        
        Process:
        1. Check if already logged in
        2. Get username from COMBOBOX or TEXTBOX
        3. Get password from textbox
        4. Search pos_data cache for matching cashier (avoids database read)
        5. Handle admin/supervisor user creation if needed (updates cache automatically)
        6. Set login status and navigate to startup form
        
        Note: All cashier lookups are performed from pos_data cache to minimize disk I/O.
        Only when creating a new admin user is a database write performed, and the cache
        is automatically updated.
        
        Parameters:
            key: Optional parameter from numpad input
        
        Returns:
            bool: True if login successful, False otherwise
        """
        logger.debug("\n" + "="*80)
        logger.debug("[LOGIN] _login method called!")
        logger.debug("="*80)
        
        # Skip if already logged in
        if self.login_succeed:
            logger.warning("[LOGIN] Already logged in, skipping")
            return True
        
        # Try to get username from COMBOBOX first (preferred method)
        from user_interface.control import ComboBox
        user_name_from_combo = ""
        has_combobox = False
        
        logger.debug("[LOGIN] Searching for CASHIER_NAME_LIST combobox...")
        for item in self.interface.window.children():
            if isinstance(item, ComboBox) and hasattr(item, 'name'):
                logger.debug("[LOGIN] Found combobox with name: '%s'", item.name)
                if item.name == ControlName.CASHIER_NAME_LIST.value:
                    user_name_from_combo = item.currentText()
                    has_combobox = True
                    logger.info("[LOGIN] ✓ Found CASHIER_NAME_LIST, selected value: '%s'", user_name_from_combo)
                    break
        
        textbox_values = self.interface.window.get_textbox_values()
        password = textbox_values.get("PASSWORD", "")

        if has_combobox:
            # Format of the list: "username (name lastname)"
            user_name = user_name_from_combo.split(" (")[0].strip()
        else:
            user_name = textbox_values.get("user_name", "").strip()
        if not user_name:
            return False

        # All lookups use pos_data (avoids database read)
        cashier = next(
            (c for c in self.pos_data.get("Cashier", [])
             if c.user_name.casefold() == user_name.casefold() and c.is_active and not c.is_deleted),
            None,
        )
        if cashier is None or not self._check_login_password(cashier, password):
            return False

        self.cashier_data = cashier
        self.login_succeed = True
        
        # Create document_data immediately after login so StatusBar can display it
        # Try to load incomplete document first, if none exists, create new empty document
        if not self.document_data:
            logger.debug("[LOGIN] No document_data after login, trying to load incomplete document...")
            if not self.load_incomplete_document():
                logger.debug("[LOGIN] No incomplete document found, creating new empty document...")
                if not self.create_empty_document():
                    logger.error("[LOGIN] Failed to create empty document")
        
        self._navigate_after_login()
        return True
    
    def _check_login_password(self, cashier, password) -> bool:
        """
        Check the password of a login, asking for a new one when needed.

        The first administrator has no password and creates it here. A password that is
        too weak (such as those of old default users) must be replaced before going on.
        """
        from core.passwords import password_problem, verify_password
        from pos.service import password_lock_service
        from user_interface.form.password_dialog import PasswordDialog

        if cashier.password:
            if not password.strip():
                return False  # choosing a name in the list also triggers the login
            if self._warn_if_locked("Login refused", cashier.id, password_lock_service.LOGIN):
                self._clear_password_textbox()
                return False
            if not verify_password(password, cashier.password):
                logger.warning("[LOGIN] Wrong password for '%s'", cashier.user_name)
                self._warn_wrong_password(
                    "Login refused", "Wrong password.", cashier.id, password_lock_service.LOGIN
                )
                self._clear_password_textbox()
                return False
            password_lock_service.clear(cashier.id, password_lock_service.LOGIN)
            if not password_problem(password, cashier.user_name):
                return True
        elif not cashier.is_administrator:
            self._warn_not_saved("Login refused", "This user has no password. Ask an administrator to set one.")
            return False

        new_password = PasswordDialog.ask_new_password(self.interface.window, cashier.user_name)
        if new_password is None:
            self._clear_password_textbox()
            return False
        old_password = cashier.password
        try:
            cashier.password = new_password
            cashier.save()
        except Exception as e:
            cashier.password = old_password
            logger.error("[LOGIN] Could not save the new password: %s", e)
            self._warn_not_saved("Nothing was saved", "Check the data and try again. If it happens again, see the log file.")
            return False
        logger.info("[LOGIN] New password created by '%s'", cashier.user_name)
        return True

    def _clear_password_textbox(self):
        from user_interface.control import TextBox

        for textbox in self.interface.window.findChildren(TextBox):
            if getattr(textbox, "name", "") == ControlName.PASSWORD.value:
                textbox.clear()
                textbox.setFocus()

    def _navigate_after_login(self):
        """
        Navigate to the appropriate form after successful login.
        Helper method to avoid code duplication.
        Clears form history to start fresh after login.
        """
        # Clear form history on login - start with fresh navigation history
        self.clear_form_history()
        
        # Navigate to startup form or SALE form
        if self.startup_form_id:
            # Get the startup form to determine its FormName
            from data_layer.model import Form
            startup_form = Form.get_by_id(self.startup_form_id)
            
            if startup_form and startup_form.name:
                # Try to find matching FormName enum
                try:
                    form_name_enum = FormName[startup_form.name.upper()]
                    self.current_form_type = form_name_enum
                except (KeyError, AttributeError):
                    # If form name doesn't match enum, default to SALE
                    self.current_form_type = FormName.SALE
            else:
                self.current_form_type = FormName.SALE
            
            # If navigating to SALE form, ensure document_data exists
            if self.current_form_type == FormName.SALE:
                if not self.document_data:
                    logger.debug("[NAVIGATE_AFTER_LOGIN] No document_data, trying to load incomplete document...")
                    if not self.load_incomplete_document():
                        logger.debug("[NAVIGATE_AFTER_LOGIN] No incomplete document found, creating new empty document...")
                        if not self.create_empty_document():
                            logger.error("[NAVIGATE_AFTER_LOGIN] Failed to create empty document")
                
            self.interface.redraw(form_id=self.startup_form_id)
        else:
            # Fallback to SALE form by name using FormName enum
            self.current_form_type = FormName.SALE
            
            # Ensure document_data exists for SALE form
            if not self.document_data:
                logger.debug("[NAVIGATE_AFTER_LOGIN] No document_data, trying to load incomplete document...")
                if not self.load_incomplete_document():
                    logger.debug("[NAVIGATE_AFTER_LOGIN] No incomplete document found, creating new empty document...")
                    if not self.create_empty_document():
                        logger.error("[NAVIGATE_AFTER_LOGIN] Failed to create empty document")
            
            self.interface.redraw(form_name=FormName.SALE.name)

        if self.current_form_type == FormName.SALE:
            self._ask_opening_cash()

    def _login_extended_event(self):
        """
        Handle extended login with additional authentication features.
        
        Currently implements same logic as regular login.
        Can be expanded for two-factor authentication, biometrics, etc.
        
        Returns:
            bool: Result of login process
        """
        return self._login_event()

    def _logout_event(self):
        """
        Handle user logout and session termination.
        
        Clears authentication status, resets session data,
        and navigates to appropriate login form based on current form's requirements.
        
        Navigation logic:
        - If current form requires need_auth=True -> navigate to LOGIN_EXT form
        - If current form requires need_login=True -> navigate to LOGIN form
        - Otherwise -> navigate to startup form or LOGIN form
        
        Returns:
            bool: Always True after successful logout
        """
        from data_layer.model import Form
        
        # Determine target form based on current form's requirements
        target_form_name = None
        
        # Check current form's authentication requirements
        if self.current_form_id:
            # Get current form from database
            current_form = Form.get_by_id(self.current_form_id)
            
            if current_form:
                if current_form.need_auth:
                    # Form requires authorization -> go to extended login
                    target_form_name = FormName.LOGIN_EXT
                    logger.debug("[LOGOUT] Current form '%s' requires authorization -> redirecting to LOGIN_EXT", current_form.name)
                elif current_form.need_login:
                    # Form requires login -> go to regular login
                    target_form_name = FormName.LOGIN
                    logger.debug("[LOGOUT] Current form '%s' requires login -> redirecting to LOGIN", current_form.name)
        
        # Clear authentication and session data
        self.login_succeed = False
        self.cashier_data = None
        self.document_data = None
        
        # Clear form navigation history
        self.clear_form_history()
        
        # Navigate to appropriate form
        if target_form_name:
            # Navigate based on current form's requirements
            self.current_form_type = target_form_name
            self.interface.redraw(form_name=target_form_name.name)
        elif self.startup_form_id:
            # Navigate to startup form
            # Get startup form to determine its FormName
            startup_form = Form.get_by_id(self.startup_form_id)
            if startup_form and startup_form.name:
                try:
                    form_name_enum = FormName[startup_form.name.upper()]
                    self.current_form_type = form_name_enum
                except (KeyError, AttributeError):
                    # If form name doesn't match enum, keep current or set to LOGIN
                    self.current_form_type = FormName.LOGIN
            else:
                self.current_form_type = FormName.LOGIN
            self.interface.redraw(form_id=self.startup_form_id)
        else:
            # Default to LOGIN form
            self.current_form_type = FormName.LOGIN
            self.interface.redraw(form_name=FormName.LOGIN.name)
        
        return True

    def _service_code_request_event(self, key=None):
        """
        Handle service code authentication request.
        
        Used for accessing service/maintenance functions that require
        special authorization beyond normal cashier credentials.
        
        Parameters:
            key: Optional parameter from numpad input
        
        Returns:
            bool: True if service code accepted, False otherwise
        """
        # TODO: Implement service code validation logic
        if key is not None:
            logger.debug("Service code request - key pressed: %s", key)
        else:
            logger.debug("Service code request - functionality to be implemented")
        return False

    def _login_service_event(self, key=None):
        """
        Handle service-level login for maintenance operations.
        
        Provides elevated access for technical personnel to perform
        system maintenance, updates, and configuration changes.
        
        Parameters:
            key: Optional parameter from numpad input
        
        Returns:
            bool: True if service login successful, False otherwise
        """
        # TODO: Implement service login logic
        if key is not None:
            logger.debug("Service login - key pressed: %s", key)
        else:
            logger.debug("Service login - functionality to be implemented")
        return False

    # ==================== NAVIGATION AND FORM EVENTS ====================

    def _back_event(self):
        """
        Handle back/return navigation.
        
        Uses the form history stack to navigate to the previous form.
        LOGIN and LOGIN_EXT forms are excluded from history.
        Requires valid authentication to prevent unauthorized navigation.
        
        Returns:
            bool: True if navigation successful, False if not authenticated or no history
        """
        logger.debug("\n[BACK] Back button pressed")
        logger.debug("[BACK] Login status: %s", self.login_succeed)
        logger.debug("[BACK] Form history length: %s", len(self.form_history))
        logger.debug("[BACK] Form history: %s", [f.name for f in self.form_history])
        
        # Require authentication for navigation
        if not self.login_succeed:
            logger.debug("[BACK] User not logged in, calling logout")
            self._logout_event()
            return False
        
        # Get the previous form from history
        previous_form_type = self.pop_form_history()
        
        if previous_form_type is None:
            # No history available, cannot go back
            logger.debug("[BACK] No form history available")
            return False
        
        logger.debug("[BACK] Previous form from history: %s", previous_form_type.name)
        
        # Find the form from database by name
        from data_layer.model import Form
        forms = Form.filter_by(name=previous_form_type.name, is_deleted=False)
        
        if not forms or len(forms) == 0:
            logger.error("[BACK] Form not found in database: %s", previous_form_type.name)
            return False
        
        previous_form = forms[0]
        logger.debug("[BACK] Found form in database: %s (ID: %s)", previous_form.name, previous_form.id)
        
        # Update current form without adding to history
        # We need to temporarily set the form directly to avoid adding to history again
        self._set_current_form_without_history(previous_form_type)
        
        # Set current_form_id as well
        self._CurrentStatus__current_form_id = previous_form.id
        logger.debug("[BACK] Set current_form_type to: %s", previous_form_type.name)
        logger.debug("[BACK] Set current_form_id to: %s", previous_form.id)
        
        # Redraw interface with previous form using form ID
        # Use skip_history_update=True to avoid adding back to history
        logger.debug("[BACK] Redrawing interface with form_id: %s", previous_form.id)
        self.interface.redraw(form_id=previous_form.id, skip_history_update=True)
        logger.info("[BACK] Back navigation completed successfully")
        return True
    
    def _set_current_form_without_history(self, form_type):
        """
        Set the current form without adding it to history.
        
        Used by back navigation to avoid polluting the history stack.
        
        Args:
            form_type (FormName): The form type to set as current
        """
        # Access private attribute directly to bypass the setter
        self._CurrentStatus__previous_form_type = self._CurrentStatus__current_form_type
        self._CurrentStatus__current_form_type = form_type

    def _close_form_event(self):
        """
        Handle form close event.
        
        Closes the current form and returns to the previous form.
        Similar to back navigation but specifically for form closure.
        
        Returns:
            bool: True if form closed successfully, False otherwise
        """
        return self._back_event()

    def _save_changes_event(self):
        """
        General panel-based save changes handler for any form.
        
        This method implements a generic save mechanism that works with any form
        that follows the panel-based pattern:
        - Forms with SAVE button must have at least one PANEL
        - Panel name matches model name (e.g., "POS_SETTINGS" -> PosSettings)
        - Textbox names inside panel match model field names (uppercase -> lowercase)
        - Example: "BACKEND_IP1" textbox -> "backend_ip1" model field
        
        This allows creating forms for any model by:
        1. Creating a form with a SAVE button
        2. Adding a PANEL with name matching the model (e.g., "CASHIER", "POS_SETTINGS")
        3. Adding labels and textboxes inside the panel with names matching model fields
        
        Returns:
            bool: True if changes saved successfully, False otherwise
        """
        logger.debug("\n" + "="*80)
        logger.debug("[SAVE_CHANGES] Save changes event triggered")
        logger.debug("="*80)
        
        # Check if user is authenticated
        if not self.login_succeed:
            logger.debug("[SAVE_CHANGES] User not authenticated")
            return False
        
        # Determine current form type
        current_form = self.current_form_type
        logger.debug("[SAVE_CHANGES] Current form: %s", current_form)
        
        try:
            # Check if interface and window are available
            if not hasattr(self, 'interface') or not self.interface:
                logger.error("[SAVE_CHANGES] ✗ Interface not available")
                return False
            
            if not hasattr(self.interface, 'window') or not self.interface.window:
                logger.error("[SAVE_CHANGES] ✗ Window not available")
                return False
            
            # Get window reference
            window = self.interface.window
            
            # Check if window is still valid
            if not window:
                logger.error("[SAVE_CHANGES] ✗ Window reference is None")
                return False
            
            try:
                # Try to access window to check if it's still valid
                _ = window.children()
            except RuntimeError:
                logger.error("[SAVE_CHANGES] ✗ Window widget already deleted")
                return False
            
            # Find all panels in the form
            if not hasattr(window, '_panels'):
                logger.error("[SAVE_CHANGES] ✗ No panels found in form")
                logger.warning("[SAVE_CHANGES] ⚠ Forms with SAVE button must have at least one PANEL")
                return False
            
            try:
                # Use a shallow copy so that a redraw triggered inside the loop
                # (e.g. after saving a new cashier) can safely call window.clear()
                # without causing "dictionary changed size during iteration".
                panels = dict(window._panels)
            except RuntimeError:
                logger.error("[SAVE_CHANGES] ✗ Cannot access panels - window widget may be deleted")
                return False
            
            logger.debug("[SAVE_CHANGES] Found %s panel(s) in form", len(panels))
            
            if len(panels) == 0:
                logger.error("[SAVE_CHANGES] ✗ No panels found in form")
                logger.warning("[SAVE_CHANGES] ⚠ Forms with SAVE button must have at least one PANEL")
                return False
            
            # A cashier may only save their own record (password); the rest is for administrators
            if any(name != "CASHIER" for name in panels) and not self._require_administrator():
                return False

            # Convert every panel first, so that nothing is saved while a field is invalid
            pending = []
            invalid_fields = []
            all_saved = True
            for panel_name, panel in panels.items():
                try:
                    _ = panel.get_content_widget() if hasattr(panel, 'get_content_widget') else None
                    textbox_values = window.get_panel_textbox_values(panel_name)
                except RuntimeError as e:
                    logger.error("[SAVE_CHANGES] ✗ Cannot read panel '%s': %s", panel_name, e)
                    all_saved = False
                    continue

                if not textbox_values:
                    logger.warning("[SAVE_CHANGES] ⚠ No textbox values found in panel %s", panel_name)
                    continue

                # Panel name (e.g. "POS_SETTINGS") matches the model class (e.g. "PosSettings")
                from data_layer.model.definition import __all__ as model_names
                import data_layer.model.definition as model_module

                model_class_name = self._panel_name_to_model_class(panel_name)
                if model_class_name not in model_names:
                    logger.error("[SAVE_CHANGES] ✗ Model class '%s' not found in model definitions", model_class_name)
                    all_saved = False
                    continue
                model_class = getattr(model_module, model_class_name)
                model_instance = self._get_model_instance(model_class_name, model_class)
                if not model_instance:
                    logger.error("[SAVE_CHANGES] ✗ Could not get or create %s instance", model_class_name)
                    all_saved = False
                    continue

                changes = {}
                for field_name, field_value in textbox_values.items():
                    if not hasattr(model_instance, field_name):
                        continue
                    if model_class_name == "Cashier":
                        if field_name == "password" and not field_value.strip():
                            continue  # empty: keep the current password
                        if field_name != "password" and not self._is_administrator():
                            continue
                    old_value = getattr(model_instance, field_name, None)
                    try:
                        new_value = self._convert_field_value(
                            model_class.__table__.columns.get(field_name), field_value, old_value
                        )
                    except ValueError as e:
                        logger.error("[SAVE_CHANGES] ✗ Invalid value for %s.%s: %s", model_class_name, field_name, e)
                        invalid_fields.append(field_name)
                        continue
                    if old_value != new_value:
                        changes[field_name] = new_value
                if model_class_name == "Cashier" and not invalid_fields:
                    problem = self._cashier_problem(model_instance, changes)
                    if problem:
                        self._warn_not_saved("Nothing was saved", problem)
                        return False
                pending.append((model_class_name, model_instance, changes))

            if invalid_fields:
                self._warn_invalid_fields(invalid_fields)
                return False

            for model_class_name, model_instance, changes in pending:
                if not changes:
                    logger.debug("[SAVE_CHANGES] No fields changed for %s", model_class_name)
                    continue
                old_values = {name: getattr(model_instance, name, None) for name in changes}
                try:
                    for field_name, new_value in changes.items():
                        setattr(model_instance, field_name, new_value)
                    model_instance.save()
                except Exception as e:
                    logger.error("[SAVE_CHANGES] ✗ Error saving %s: %s", model_class_name, e)
                    all_saved = False
                    # The instance may be a cache in use: do not keep values that were not stored
                    for field_name, old_value in old_values.items():
                        setattr(model_instance, field_name, old_value)
                    continue
                logger.info("[SAVE_CHANGES] ✓ Saved %s field(s) to %s", len(changes), model_class_name)
                if model_class_name == "Cashier" and "password" in changes:
                    from pos.service import password_lock_service
                    password_lock_service.clear(model_instance.id, password_lock_service.LOGIN)
                self._update_model_cache(model_class_name, model_instance)

            if all_saved:
                logger.info("[SAVE_CHANGES] ✓ All panels saved successfully")
            else:
                self._warn_not_saved(
                    "Some changes were not saved",
                    "Check the data and try again. If it happens again, see the log file.",
                )
            return all_saved

        except Exception as e:
            logger.error("[SAVE_CHANGES] ✗ Error in save_changes: %s", e)
            self._warn_not_saved(
                "Some changes were not saved",
                "Check the data and try again. If it happens again, see the log file.",
            )
            return False

    def _cashier_problem(self, cashier, changes) -> str:
        """Return why the changes of a user cannot be saved, or "" when they can."""
        from core.passwords import password_problem
        from data_layer.model import Cashier as CashierModel

        def after(field):
            return changes[field] if field in changes else getattr(cashier, field, None)

        if not self._is_administrator() and cashier.id != self.cashier_data.id:
            return "Only administrators can use this function."
        user_name = after("user_name") or ""
        if not user_name or not after("name"):
            return "Fill in the username and the name."
        if " (" in user_name:
            return "The username cannot have parentheses."
        if "password" in changes:
            problem = password_problem(changes["password"], user_name)
            if problem:
                return problem
        elif not after("password") and not after("is_administrator"):
            return "Create a password for this user."

        others = [
            c for c in CashierModel.get_all() + CashierModel.get_all(is_deleted=True) if c.id != cashier.id
        ]
        if any(c.user_name.casefold() == user_name.casefold() for c in others):
            return "Another user already has this username."
        if any(c.no == after("no") for c in others):
            return "Another user already has this number."
        if not (after("is_administrator") and after("is_active")) and not any(
            c.is_administrator and c.is_active and c.password and not c.is_deleted for c in others
        ):
            return "At least one active administrator is needed."
        return ""

    @staticmethod
    def _convert_field_value(column, text, old_value):
        """
        Convert the text of an input field to the type of its database column.

        An empty number becomes None ("not set") when the column allows it.

        Raises:
            ValueError: If the text does not fit the column.
        """
        text = text.strip()
        try:
            python_type = column.type.python_type
        except (AttributeError, NotImplementedError):
            python_type = str

        if python_type is bool:
            return text.lower() in ('true', '1', 'yes', 'on')
        if python_type in (int, float, Decimal):
            if not text:
                if column.nullable:
                    return None
                raise ValueError("a value is required")
            if python_type is int:
                return int(text)
            try:
                number = Decimal(text)
            except InvalidOperation as exc:
                raise ValueError(f"'{text}' is not a number") from exc
            if not number.is_finite():
                raise ValueError(f"'{text}' is not a number")
            return number
        if python_type in (datetime, time, UUID):
            if not text:
                if column.nullable:
                    return None
                raise ValueError("a value is required")
            if python_type is UUID:
                return UUID(text)
            if python_type is time:
                return GeneralEvent._parse_typed_time(text).time()
            return GeneralEvent._parse_typed_date_time(text)
        if not text and old_value is None and column is not None and column.nullable:
            return None
        return text

    @staticmethod
    def _parse_typed_date_time(text):
        """Parse "2026-12-31" with an optional time; ValueError if invalid."""
        try:
            return datetime.fromisoformat(text)
        except ValueError:
            day, _, clock = text.partition(" ")
            return datetime.combine(
                datetime.strptime(day, "%Y-%m-%d"), GeneralEvent._parse_typed_time(clock).time()
            )

    @staticmethod
    def _parse_typed_time(text):
        """Parse "8:30" or "08:30:00"; ValueError if invalid."""
        return datetime.strptime(text.strip(), "%H:%M:%S" if text.count(":") == 2 else "%H:%M")

    def _convert_detail_values(self, form_name, model_class, values, editable_fields):
        """
        Convert the fields typed in a detail dialog, warning the operator about invalid ones.

        Returns:
            dict | None: Field name -> value to store, or None when nothing may be saved.
        """
        converted, invalid_fields = {}, []
        for field_name, text in values.items():
            if field_name not in editable_fields:
                continue
            column = model_class.__table__.columns[field_name]
            try:
                value = self._convert_field_value(column, text or "", None)
                if value == "" and not column.nullable:
                    raise ValueError("a value is required")
            except ValueError as e:
                logger.error("[DETAIL_SAVE] Invalid value for %s.%s: %s", model_class.__name__, field_name, e)
                invalid_fields.append(field_name)
                continue
            converted[field_name] = value
        if invalid_fields:
            self._warn_invalid_fields(invalid_fields, form_name)
            return None
        return converted

    def _warn_detail_save_error(self, error):
        """Tell the operator that the database refused the data of a detail dialog."""
        if "UNIQUE constraint" in str(error) and ".code" in str(error):
            self._warn_not_saved("Nothing was saved", "Another record already uses this code.")
        else:
            self._warn_not_saved(
                "Some changes were not saved",
                "Check the data and try again. If it happens again, see the log file.",
            )

    def _warn_invalid_fields(self, field_names, form_name=None):
        """
        Tell the operator which fields must be fixed, using the labels shown on the form.

        form_name is needed for dialogs; the default is the form in the main window.
        """
        from core.i18n import tr
        from data_layer.model import Form, FormControl

        form_id = self.current_form_id
        if form_name:
            forms = Form.filter_by(name=form_name, is_deleted=False)
            form_id = forms[0].id if forms else None
        labels = []
        for field_name in field_names[:4]:
            label = field_name
            try:
                controls = FormControl.filter_by(
                    fk_form_id=form_id, name=f"LBL_{field_name.upper()}", is_deleted=False
                )
                if controls and controls[0].caption1:
                    label = tr(controls[0].caption1).rstrip(": ")
            except Exception as e:
                logger.warning("[SAVE_CHANGES] Label of field '%s' not found: %s", field_name, e)
            labels.append(label)
        if len(field_names) > len(labels):
            labels.append("...")
        self._warn_not_saved("Nothing was saved", "Check these fields:\n" + ", ".join(labels))

    def _warn_not_saved(self, title, message):
        """Show a blocking error dialog; never raises."""
        try:
            from user_interface.form.message_form import MessageForm

            dialogs = getattr(self.interface, "active_dialogs", None)
            parent = dialogs[-1] if dialogs else self.interface.window
            MessageForm.show_error(parent, title, message)
        except Exception as e:
            logger.error("[SAVE_CHANGES] Could not show warning '%s': %s", title, e)

    def _panel_name_to_model_class(self, panel_name):
        """
        Convert panel name to model class name.
        
        Args:
            panel_name (str): Panel name in uppercase (e.g., "POS_SETTINGS")
            
        Returns:
            str: Model class name in PascalCase (e.g., "PosSettings")
        """
        # Convert uppercase with underscores to PascalCase
        # POS_SETTINGS -> PosSettings
        # CASHIER -> Cashier
        # CASHIER_INFO -> CashierInfo
        parts = panel_name.lower().split('_')
        model_class_name = ''.join(word.capitalize() for word in parts)
        return model_class_name
    
    def _get_model_instance(self, model_class_name, model_class):
        """
        Get model instance for saving.
        
        Tries to get from CurrentData cache first (for commonly used models),
        otherwise gets from database or creates new instance.
        
        Args:
            model_class_name (str): Model class name (e.g., "PosSettings", "Cashier")
            model_class: Model class object
            
        Returns:
            Model instance or None if error
        """
        # Check if this model is cached in CurrentData
        if model_class_name == "PosSettings":
            model_instance = self.pos_settings
            if not model_instance:
                logger.error("[SAVE_CHANGES] ✗ PosSettings instance not found in CurrentData")
                return None
            return model_instance
        
        elif model_class_name == "Cashier":
            # Use editing_cashier if set (admin editing another cashier),
            # otherwise fall back to the logged-in cashier_data
            model_instance = self._editing_cashier or self.cashier_data
            if not model_instance:
                logger.error("[SAVE_CHANGES] ✗ Cashier instance not found in CurrentData")
                return None
            # Unwrap if it's an AutoSaveModel
            if hasattr(model_instance, 'unwrap'):
                model_instance = model_instance.unwrap()
            return model_instance

        elif model_class_name in ("LoyaltyProgram", "LoyaltyProgramPolicy", "LoyaltyRedemptionPolicy"):
            from pos.service.loyalty_settings_model import get_settings_form_loyalty_instance
            inst = get_settings_form_loyalty_instance(model_class_name)
            if not inst:
                logger.error("[SAVE_CHANGES] ✗ No %s row found for settings form", model_class_name)
            return inst
        
        else:
            # For other models, get the first instance or create new
            try:
                instances = model_class.get_all(is_deleted=False)
                if instances and len(instances) > 0:
                    return instances[0]
                else:
                    logger.warning("[SAVE_CHANGES] ⚠ No %s instance found, creating new...", model_class_name)
                    return model_class()
            except Exception as e:
                logger.error("[SAVE_CHANGES] ✗ Error getting %s instance: %s", model_class_name, e)
                return None
    
    def _update_model_cache(self, model_class_name, model_instance):
        """
        Update CurrentData cache for commonly used models.
        
        Args:
            model_class_name (str): Model class name (e.g., "PosSettings", "Cashier")
            model_instance: Model instance that was just saved
        """
        if model_class_name == "PosSettings":
            self.pos_settings = model_instance
            logger.info("[SAVE_CHANGES] ✓ Updated pos_settings cache")
        elif model_class_name == "Cashier":
            self._editing_cashier = model_instance
            # Also update cashier_data if this is the logged-in cashier
            logged_in = self._cashier_data
            if logged_in and hasattr(logged_in, 'unwrap'):
                logged_in = logged_in.unwrap()
            if logged_in and model_instance and getattr(logged_in, 'id', None) == getattr(model_instance, 'id', None):
                self.cashier_data = model_instance
            # Keep pos_data cache in sync (handles both new inserts and updates)
            if hasattr(self, 'update_pos_data_cache'):
                self.update_pos_data_cache(model_instance)
            # After saving a brand-new cashier, redraw the form so the combobox and
            # ADD_NEW_CASHIER button reappear with the new cashier pre-selected.
            if getattr(self, '_is_adding_new_cashier', False):
                self._is_adding_new_cashier = False
                self.interface.redraw(form_name=FormName.CASHIER.name)
            logger.info("[SAVE_CHANGES] ✓ Updated editing_cashier cache")
        elif model_class_name == "Store":
            self.update_pos_data_cache(model_instance)
            logger.info("[SAVE_CHANGES] ✓ Updated Store cache")
        # Add other cached models here as needed
    
    def _redraw_form_event(self):
        """
        Handle form redraw/refresh event.
        
        Forces a complete redraw of the current form, useful for
        updating display after data changes or window resize.
        
        Returns:
            bool: True if redraw successful, False otherwise
        """
        if self.login_succeed:
            if self.current_form_id:
                self.interface.redraw(form_id=self.current_form_id)
            else:
                form_name = self.current_form_type.name
                self.interface.redraw(form_name=form_name)
            return True
        return False

    def _update_sale_screen_controls(self):
        """
        Update sale/payment screen controls (sale_list, amount_table, payment_list)
        from document_data when transaction_status is ACTIVE.

        Used for FormName.SALE and FormName.PAYMENT after each main-window draw so
        totals and tender lines stay aligned when switching between those forms.

        This method delegates to SaleService for the actual update logic.
        
        Returns:
            bool: True if update successful, False otherwise
        """
        try:
            # Check if document_data exists
            if not self.document_data:
                logger.debug("[UPDATE_SALE_SCREEN] No document_data found")
                return False
            
            # Get window reference
            window = self.interface.window
            if not window:
                logger.error("[UPDATE_SALE_SCREEN] Window not found")
                return False
            
            # Delegate to SaleService
            from pos.service.sale_service import SaleService
            return SaleService.update_sale_screen_controls(
                window=window,
                document_data=self.document_data,
                pos_data=self.pos_data if hasattr(self, 'pos_data') else None
            )
            
        except Exception as e:
            logger.error("[UPDATE_SALE_SCREEN] Error updating sale screen controls: %s", e)
            return False

    # ==================== MAIN NAVIGATION EVENTS ====================

    def _sales_form_event(self):
        """
        Navigate to sales form.
        
        Transitions to the main sales interface where transactions
        are processed. Requires valid authentication.
        
        Creates a new empty document if one doesn't exist or loads
        incomplete document from database. After form is redrawn,
        updates controls if transaction_status is ACTIVE.
        
        Returns:
            bool: True if navigation successful, False if not authenticated
        """
        if self.login_succeed:
            self.current_form_type = FormName.SALE
            
            # Ensure document_data exists - try to load incomplete document first,
            # if none exists, create a new empty document
            if not self.document_data:
                logger.debug("[SALES_FORM] No document_data, trying to load incomplete document...")
                if not self.load_incomplete_document():
                    logger.debug("[SALES_FORM] No incomplete document found, creating new empty document...")
                    if not self.create_empty_document():
                        logger.error("[SALES_FORM] Failed to create empty document")
                        # Continue anyway - form will open but transaction won't work
            
            # Redraw the form (Interface.draw schedules _update_sale_screen_controls for SALE)
            self.interface.redraw(form_name=FormName.SALE.name)
            self._ask_opening_cash()

            return True
        else:
            self._logout_event()
            return False

    def _settings_form_event(self):
        """
        Navigate to the settings hub (POS / Loyalty / Campaign shortcuts).
        
        Returns:
            bool: True if navigation successful, False if not authenticated
        """
        if self.login_succeed:
            self.current_form_type = FormName.SETTINGS_MENU
            self.interface.redraw(form_name=FormName.SETTINGS_MENU.name)
            return True
        else:
            self._logout_event()
            return False

    def _pos_settings_form_event(self) -> bool:
        if self.login_succeed:
            self.current_form_type = FormName.POS_SETTINGS
            self.interface.redraw(form_name=FormName.POS_SETTINGS.name)
            return True
        self._logout_event()
        return False

    def _store_settings_form_event(self) -> bool:
        if self.login_succeed:
            self.current_form_type = FormName.STORE_SETTINGS
            self.interface.redraw(form_name=FormName.STORE_SETTINGS.name)
            return True
        self._logout_event()
        return False

    def _loyalty_settings_form_event(self) -> bool:
        if self.login_succeed:
            self.current_form_type = FormName.LOYALTY_SETTINGS
            self.interface.redraw(form_name=FormName.LOYALTY_SETTINGS.name)
            return True
        self._logout_event()
        return False

    def _closure_form_event(self):
        """
        Navigate to end-of-day closure form.
        
        Accesses the closure interface for end-of-shift operations,
        cash counting, and daily reporting.
        
        Returns:
            bool: True if navigation successful, False if not authenticated
        """
        if self.login_succeed:
            self.current_form_type = FormName.CLOSURE
            self.interface.redraw(form_name=FormName.CLOSURE.name)
            return True
        else:
            self._logout_event()
            return False

    # ==================== MENU NAVIGATION EVENTS ====================

    def _main_menu_form_event(self):
        """
        Navigate to function menu form.
        
        Displays available system functions and operations menu.
        
        Returns:
            bool: True if navigation successful, False if not authenticated
        """
        if self.login_succeed:
            self.current_form_type = FormName.MAIN_MENU
            self.interface.redraw(form_name=FormName.MAIN_MENU.name)
            return True
        else:
            self._logout_event()
            return False

    def _service_form_event(self):
        """
        Navigate to service form.
        """
        if self.login_succeed:
            self.current_form_type = FormName.SERVICE
            self.interface.redraw(form_name=FormName.SERVICE.name)
            return True
        else:
            self._logout_event()
            return False

    def _report_form_event(self):
        """
        Navigate to reports menu.
        
        Accesses reporting interface and report generation options.
        
        Returns:
            bool: True if navigation successful, False if not authenticated
        """
        if self.login_succeed:
            self.current_form_type = FormName.REPORT
            self.interface.redraw(form_name=FormName.REPORT.name)
            return True
        else:
            self._logout_event()
            return False

    # ==================== USER MANAGEMENT EVENTS ====================

    def _cashier_form_event(self):
        """
        Handle cashier management operations.
        
        Access cashier selection, information display, or management interface.
        Sets editing_cashier to the currently logged-in cashier before rendering.
        
        Returns:
            bool: True if operation successful, False otherwise
        """
        if self.login_succeed:
            logged_in = self.cashier_data
            if logged_in and hasattr(logged_in, 'unwrap'):
                logged_in = logged_in.unwrap()
            self._editing_cashier = logged_in
            # Reset add-new flag when entering the form normally
            self._is_adding_new_cashier = False
            self.current_form_type = FormName.CASHIER
            self.interface.redraw(form_name=FormName.CASHIER.name)
            return True
        else:
            self._logout_event()
            return False

    def _select_cashier_event(self, index=0):
        """
        Handle cashier selection from the CASHIER_MGMT_LIST combobox.
        
        Loads the selected cashier's data into the form by updating editing_cashier
        and redrawing the form.
        
        Args:
            index (int): The index of the selected item in the combobox
        
        Returns:
            bool: True if selection successful, False otherwise
        """
        if not self.login_succeed:
            return False

        # Guard against re-entrant calls that can occur when rapid combobox
        # changes queue multiple currentIndexChanged signals before the previous
        # redraw has finished destroying the old widget tree.
        if getattr(self, '_select_cashier_in_progress', False):
            return False
        self._select_cashier_in_progress = True

        try:
            from data_layer.model import Cashier
            logged_in = self.cashier_data
            if logged_in and hasattr(logged_in, 'unwrap'):
                logged_in = logged_in.unwrap()
            is_admin = logged_in.is_administrator if logged_in else False

            cashiers = Cashier.get_all(is_deleted=False) if is_admin else (
                [logged_in] if logged_in else []
            )

            if 0 <= index < len(cashiers):
                selected = cashiers[index]
                self._editing_cashier = selected
                self.interface.redraw(form_name=FormName.CASHIER.name)
                logger.info("[SELECT_CASHIER] ✓ Switched editing cashier to: %s", selected.user_name)
                return True
            else:
                logger.warning("[SELECT_CASHIER] ⚠ Index %s out of range (total: %s)", index, len(cashiers))
                return False

        except Exception as e:
            logger.error("[SELECT_CASHIER] ✗ Error selecting cashier: %s", e)
            return False
        finally:
            self._select_cashier_in_progress = False

    def _add_new_cashier_event(self):
        """
        Handle add new cashier operation.

        Manipulates existing form controls in-place (no form redraw) to avoid the
        "new form opened" sensation.  Steps:
          1. Prepare a blank Cashier instance as _editing_cashier.
          2. Clear every textbox inside the CASHIER panel.
          3. Hide the CASHIER_MGMT_LIST combobox (would show a wrong cashier).
          4. Hide this button itself (prevents repeated presses).

        After the operator fills in the fields and presses SAVE, the generic
        _save_changes_event performs an INSERT (new instance has no id).
        _update_model_cache then redraws the form to restore the normal view
        with the new cashier pre-selected in the combobox.

        Access restricted to logged-in administrators (is_administrator == True).

        Returns:
            bool: True if form prepared successfully, False otherwise
        """
        logger.debug("\n[ADD_NEW_CASHIER] Add new cashier event triggered")

        if not self.login_succeed:
            logger.debug("[ADD_NEW_CASHIER] User not logged in")
            return False

        logged_in = self.cashier_data
        if logged_in and hasattr(logged_in, 'unwrap'):
            logged_in = logged_in.unwrap()

        if not logged_in or not getattr(logged_in, 'is_administrator', False):
            logger.warning("[ADD_NEW_CASHIER] Access denied - not an administrator")
            return False

        from data_layer.model import Cashier as CashierModel
        from data_layer.enums import ControlName
        # Numbers of deleted users are still taken in the database
        next_no = max(
            (c.no for c in CashierModel.get_all() + CashierModel.get_all(is_deleted=True)), default=0
        ) + 1
        new_cashier = CashierModel(no=next_no, is_administrator=False, is_active=True)
        self._editing_cashier = new_cashier
        self._is_adding_new_cashier = True

        window = getattr(self.interface, 'window', None)
        if not window:
            logger.error("[ADD_NEW_CASHIER] ✗ Window not available")
            return False

        try:
            from user_interface.control import TextBox, CheckBox, ComboBox, Button

            # 1. Clear all textboxes / reset checkboxes inside the CASHIER panel
            panel = window._panels.get('CASHIER') if hasattr(window, '_panels') else None
            if panel:
                content = panel.get_content_widget()
                if content:
                    for child in content.findChildren(TextBox):
                        field = getattr(child, 'name', '').lower()
                        if field == 'no':
                            child.setText(str(next_no))
                        else:
                            child.clear()
                            child.setPlaceholderText("")
                    for child in content.findChildren(CheckBox):
                        field = getattr(child, 'name', '').lower()
                        child.setChecked(field == 'is_active')

                    # 2. Hide CASHIER_MGMT_LIST combobox (inside panel)
                    for child in content.findChildren(ComboBox):
                        if getattr(child, 'name', '') == ControlName.CASHIER_MGMT_LIST.value:
                            child.hide()
                            logger.debug("[ADD_NEW_CASHIER] Hid CASHIER_MGMT_LIST combobox")

            # 3. Hide ADD_NEW_CASHIER button (direct window child)
            for child in window.children():
                if isinstance(child, Button):
                    if getattr(child, 'control_name', '') == ControlName.ADD_NEW_CASHIER.value:
                        child.hide()
                        logger.debug("[ADD_NEW_CASHIER] Hid ADD_NEW_CASHIER button")

        except Exception as exc:
            logger.error("[ADD_NEW_CASHIER] ✗ Error manipulating controls: %s", exc)
            return False

        logger.info("[ADD_NEW_CASHIER] ✓ Form cleared for new cashier entry")
        return True

    def _customer_form_event(self):
        """
        Handle customer management operations (legacy entry point).

        Delegates to ``_customer_list_form_event`` which navigates to the
        fully DB-driven Customer List / search form.

        Returns:
            bool: True if operation successful, False otherwise
        """
        return self._customer_list_form_event()
    
    # ==================== DYNAMIC FORM NAVIGATION ====================
    
    def _navigate_to_form(self, target_form_id, transition_mode="REPLACE"):
        """
        Navigate to a form dynamically based on database definition.
        
        This method handles navigation to forms defined in the database.
        It supports two transition modes:
        - MODAL: Show the form as a modal dialog (temporary, doesn't close current form)
        - REPLACE: Replace the current form with the new one (closes current form)
        
        Args:
            target_form_id (str or UUID): The ID of the target form
            transition_mode (str): Either "MODAL" or "REPLACE" (default: "REPLACE")
            
        Returns:
            bool: True if navigation successful, False otherwise
        """
        try:
            from data_layer.model import Form
            
            # Get the target form
            target_form = Form.get_by_id(target_form_id)
            
            if not target_form:
                logger.error("Form not found: %s", target_form_id)
                return False
            
            # Check if form requires login
            if target_form.need_login and not self.login_succeed:
                logger.debug("Login required to access form: %s", target_form.name)
                return False
            
            # Check if form requires special authorization
            if target_form.need_auth:
                # TODO: Implement authorization check
                logger.debug("Authorization check for form: %s", target_form.name)
            
            # Navigate based on transition mode
            if transition_mode.upper() == "MODAL":
                # Show as modal dialog (don't update current_form_type for modal dialogs)
                result = self.interface.show_modal(form_id=target_form_id)
                return result == 1  # QDialog.Accepted
            else:
                # Replace current form - update current_form_type
                if target_form.name:
                    try:
                        form_name_enum = FormName[target_form.name.upper()]
                        self.current_form_type = form_name_enum
                    except (KeyError, AttributeError):
                        # If form name doesn't match enum, keep current
                        pass
                self.interface.redraw(form_id=target_form_id)
                return True
                
        except Exception as e:
            logger.error("Error navigating to form %s: %s", target_form_id, str(e))
            return False