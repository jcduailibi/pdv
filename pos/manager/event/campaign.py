"""
Campaign list and detail events (administrators).
"""

from __future__ import annotations

from uuid import UUID

from data_layer.enums import ControlName, EventName, FormName

from core.logger import get_logger

logger = get_logger(__name__)


class CampaignEvent:
    """Handlers for CAMPAIGN_LIST and CAMPAIGN_DETAIL dynamic forms."""

    def _require_admin_campaign_access(self) -> bool:
        logged_in = getattr(self, "cashier_data", None)
        if logged_in and hasattr(logged_in, "unwrap"):
            logged_in = logged_in.unwrap()
        if not logged_in or not getattr(logged_in, "is_administrator", False):
            try:
                from user_interface.form.message_form import MessageForm

                win = getattr(self.interface, "window", None)
                if win:
                    MessageForm.show_error(
                        win,
                        "Only administrators can manage campaigns.",
                        "Access denied",
                    )
            except Exception:
                pass
            logger.warning("[CAMPAIGN] Access denied — not an administrator")
            return False
        return True

    def _campaign_list_form_event(self) -> bool:
        if not self.login_succeed:
            self._logout_event()
            return False
        if not self._require_admin_campaign_access():
            return False
        self.current_form_type = FormName.CAMPAIGN_LIST
        self.interface.redraw(form_name=FormName.CAMPAIGN_LIST.name)
        return True

    def _campaign_search_event(self) -> bool:
        if not self.login_succeed:
            return False
        if not self._require_admin_campaign_access():
            return False
        try:
            from sqlalchemy import or_

            from user_interface.control import DataGrid, TextBox

            from data_layer.engine import Engine
            from data_layer.model.definition.campaign import Campaign

            window = self.interface.window
            if not window:
                logger.error("[CAMPAIGN_SEARCH] Window not available")
                return False

            search_term = ""
            for child in window.children():
                if isinstance(child, TextBox):
                    name = getattr(child, "name", "") or getattr(child, "__name__", "")
                    if name == ControlName.CAMPAIGN_SEARCH_TEXTBOX.value:
                        search_term = child.text().strip()
                        break

            engine = Engine()
            with engine.get_session() as session:
                q = session.query(Campaign).filter(Campaign.is_deleted.is_(False))
                if search_term:
                    like = f"%{search_term}%"
                    q = q.filter(
                        or_(
                            Campaign.code.ilike(like),
                            Campaign.name.ilike(like),
                        )
                    )
                rows = q.order_by(Campaign.code).limit(500).all()

            columns = ["Code", "Name", "Active", "Type id", "Priority", "Coupon"]
            grid_rows = []
            campaign_ids = []
            for c in rows:
                grid_rows.append(
                    [
                        c.code or "",
                        c.name or "",
                        "Y" if c.is_active else "N",
                        str(c.fk_campaign_type_id) if c.fk_campaign_type_id else "",
                        str(c.priority) if c.priority is not None else "",
                        "Y" if c.requires_coupon else "N",
                    ]
                )
                campaign_ids.append(str(c.id))

            for child in window.children():
                if isinstance(child, DataGrid):
                    if getattr(child, "name", "") == ControlName.CAMPAIGN_LIST_DATAGRID.value:
                        child.set_columns(columns)
                        child.set_data(grid_rows)
                        child._campaign_ids = campaign_ids
                        break

            logger.info("[CAMPAIGN_SEARCH] Listed %s campaign(s)", len(grid_rows))
            return True
        except Exception as exc:
            logger.error("[CAMPAIGN_SEARCH] Error: %s", exc)
            return False

    def _campaign_detail_event(self) -> bool:
        if not self.login_succeed:
            return False
        if not self._require_admin_campaign_access():
            return False
        try:
            from user_interface.control import DataGrid

            window = self.interface.window
            if not window:
                logger.error("[CAMPAIGN_DETAIL] Window not available")
                return False

            campaign_id = None
            for child in window.children():
                if isinstance(child, DataGrid):
                    if getattr(child, "name", "") == ControlName.CAMPAIGN_LIST_DATAGRID.value:
                        idx = child.get_selected_row_index()
                        ids = getattr(child, "_campaign_ids", [])
                        if 0 <= idx < len(ids):
                            campaign_id = ids[idx]
                        break

            if not campaign_id:
                logger.warning("[CAMPAIGN_DETAIL] No campaign selected")
                return False

            self.current_campaign_id = campaign_id
            self.interface.show_modal(form_name=FormName.CAMPAIGN_DETAIL.name)
            logger.info("[CAMPAIGN_DETAIL] Opened campaign id=%s", campaign_id)
            return True
        except Exception as exc:
            logger.error("[CAMPAIGN_DETAIL] Error: %s", exc)
            return False

    def _campaign_detail_save_event(self) -> bool:
        if not self.login_succeed:
            return False
        if not self._require_admin_campaign_access():
            return False

        try:
            active_dialogs = getattr(self.interface, "active_dialogs", [])
            if not active_dialogs:
                logger.error("[CAMPAIGN_DETAIL_SAVE] No active dialog")
                return False
            dialog = active_dialogs[-1]
            values = dialog.get_panel_textbox_values("CAMPAIGN")
            if not values:
                logger.warning("[CAMPAIGN_DETAIL_SAVE] No CAMPAIGN panel values")
                return False

            cid = getattr(self, "current_campaign_id", None)
            if not cid:
                logger.error("[CAMPAIGN_DETAIL_SAVE] current_campaign_id not set")
                return False
            if isinstance(cid, str):
                cid = UUID(cid)

            from data_layer.engine import Engine
            from data_layer.model.definition.campaign import Campaign

            converted = self._convert_detail_values(
                FormName.CAMPAIGN_DETAIL.name, Campaign, values,
                {
                    "code", "name", "description", "fk_campaign_type_id", "discount_type",
                    "discount_value", "discount_percentage", "max_discount_amount",
                    "min_purchase_amount", "max_purchase_amount", "buy_quantity", "get_quantity",
                    "start_date", "end_date", "start_time", "end_time", "days_of_week", "priority",
                    "is_combinable", "is_active", "is_auto_apply", "requires_coupon",
                    "usage_limit_per_customer", "total_usage_limit", "total_usage_count",
                    "notification_message",
                },
            )
            if converted is None:
                return False

            engine = Engine()
            with engine.get_session() as session:
                camp = session.query(Campaign).filter(Campaign.id == cid).first()
                if not camp:
                    logger.error("[CAMPAIGN_DETAIL_SAVE] Campaign not found")
                    return False

                for field_name, value in converted.items():
                    setattr(camp, field_name, value)

                session.commit()

            if hasattr(self, "refresh_active_campaign_cache"):
                self.refresh_active_campaign_cache()

            logger.info("[CAMPAIGN_DETAIL_SAVE] Saved campaign id=%s", cid)
            return True
        except Exception as exc:
            logger.error("[CAMPAIGN_DETAIL_SAVE] Error: %s", exc)
            self._warn_detail_save_error(exc)
            return False
