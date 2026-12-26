import hashlib
import json
from uuid import UUID

from psycopg2.errors import UniqueViolation

from odoo import _, fields, models
from odoo.exceptions import AccessError, ConcurrencyError, ValidationError
from odoo.tools import SQL


MANAGER = "gt_live_restaurant_order_handover.group_handover_manager"
DEVICE = "gt.pos.handover.device"
REQUEST = "gt.pos.handover.request"
OPERATION = "gt.pos.handover.operation"
EVENT = "gt.pos.handover.event"
EVENTS = {
    "claim": "ownership_assigned", "request": "handover_requested",
    "accept": "handover_accepted", "reject": "handover_rejected",
    "cancel": "handover_cancelled", "takeover": "manager_takeover",
    "close": "ownership_closed",
}


def _uuid(value):
    try:
        if not isinstance(value, str):
            _invalid()
        return str(UUID(value))
    except ValueError:
        _invalid()


def _invalid():
    raise ValidationError(_("Invalid handover parameters."))


def _lock(records, exclusive=False):
    if not records:
        return
    records.flush_recordset()
    records.env.cr.execute(SQL(
        "SELECT id FROM %s WHERE id IN %s ORDER BY id FOR %s",
        SQL.identifier(records._table), tuple(records.ids),
        SQL("UPDATE") if exclusive else SQL("SHARE"),
    ))
    if records.env.cr.rowcount != len(records):
        raise AccessError(_("Handover resources unavailable."))
    records.invalidate_recordset()


class Ownership(models.Model):
    _inherit = "pos.order"

    def _gt_lock_order(self):
        self.ensure_one()
        _lock(self, exclusive=True)

    def _gt_actor(self, identifier, token):
        self.ensure_one()
        if self.env.su or not isinstance(identifier, str) or not isinstance(token, str):
            raise AccessError(_("Authenticated device required."))
        self.check_access("read")
        self.check_access("write")
        config, session = self.config_id, self.session_id
        devices = self.env[DEVICE]
        actor = devices._authenticate_device(config.id, identifier, token)
        if self.company_id != self.env.company or session != actor.session_id:
            raise AccessError(_("Order outside device scope."))
        _lock(config)
        _lock(session)
        self._gt_lock_order()
        # Scope peer access to this one authenticated session. Lock before checking revocation.
        peers = devices.sudo().search([
            ("session_id", "=", session.id), ("config_id", "=", config.id),
            ("company_id", "=", self.env.company.id), ("revoked_at", "=", False),
        ])
        _lock(peers)
        self.check_access("write")
        actor = devices._authenticate_device(config.id, identifier, token)
        if (self.session_id != actor.session_id or self.config_id != actor.config_id
                or self.company_id != actor.company_id or actor not in peers):
            raise AccessError(_("Order outside device scope."))
        if (self.state != "draft" or self.gt_handover_state == "closed"
                or self.payment_ids or self.amount_paid or not self.uuid):
            raise ValidationError(_("Only unpaid open drafts are eligible."))
        return actor, peers

    def _gt_peer_valid(self, peer):
        if not peer or not peer.credential_digest or peer.revoked_at:
            return False
        user = peer.user_id
        if not user.active or self.company_id not in user.company_ids:
            return False
        other = self.with_user(user).with_context(allowed_company_ids=[self.company_id.id])
        try:
            session = other.env[DEVICE]._authorized_session(self.config_id.id)
            other.check_access("read")
            other.check_access("write")
        except AccessError:
            return False
        return session == self.session_id

    def _gt_owner(self, actor):
        if self.gt_owner_device_id != actor or self.gt_owner_user_id != self.env.user:
            raise AccessError(_("Current owner required."))

    def _gt_revision_check(self, expected):
        if type(expected) is not int or expected < 0 or expected != self.gt_revision:
            raise ValidationError(_("Stale order revision. Refresh the order."))

    def _gt_authorize_edit(self, identifier, token, expected):
        actor, _peers = self._gt_actor(identifier, token)
        self._gt_owner(actor)
        if self.gt_handover_state != "owned":
            raise ValidationError(_("Editing is frozen during handover."))
        self._gt_revision_check(expected)
        return actor

    def _gt_receivers(self, identifier, token):
        actor, peers = self._gt_actor(identifier, token)
        self._gt_owner(actor)
        if self.gt_handover_state != "owned":
            raise ValidationError(_("Order unavailable for handover."))
        return [{"identifier": peer.identifier, "name": peer.user_id.name}
                for peer in peers if peer != actor and self._gt_peer_valid(peer)]

    def _gt_draft_digest(self):
        """Detect visible draft changes pending Phase 3 native revision guards."""
        data = [
            self.uuid, self.table_id.id, self.partner_id.id, self.user_id.id,
            self.pricelist_id.id, self.fiscal_position_id.id, self.customer_count,
            self.general_customer_note, self.internal_note, self.amount_total, self.amount_tax,
            self.amount_return, sorted(self.course_ids.ids), sorted(self.prep_order_ids.ids),
            [[line.id, line.uuid, line.product_id.id, line.qty, line.price_unit, line.discount,
              line.price_subtotal, line.price_subtotal_incl, sorted(line.tax_ids.ids),
              sorted(line.attribute_value_ids.ids), line.customer_note, line.note]
             for line in self.lines.sorted("id")],
        ]
        return hashlib.sha256(json.dumps(data, separators=(",", ":")).encode()).hexdigest()

    def _gt_pending(self):
        return self.env[REQUEST].sudo().search([
            ("order_id", "=", self.id), ("state", "=", "pending"),
        ], limit=1)

    def _gt_operate(self, identifier, token, action, expected, operation_uuid, *,
                    target=None, request=None, reason=""):
        """Private, authenticated command boundary. No client-selected principal or context."""
        if (action not in EVENTS or action == "close" or type(expected) is not int
                or expected < 0 or not isinstance(reason, str) or len(reason) > 1000
                or (target is not None) != (action in ("request", "takeover"))
                or (request is not None) != (action in ("accept", "reject", "cancel"))):
            _invalid()
        key = _uuid(operation_uuid)
        target = _uuid(target) if target is not None else None
        request = _uuid(request) if request is not None else None
        reason = reason.strip()
        actor, peers = self._gt_actor(identifier, token)
        manager = self.env.user.has_group(MANAGER)
        if action == "takeover" or (action == "claim" and self.create_uid != self.env.user):
            if not manager:
                raise AccessError(_("Handover manager required."))
            if not reason:
                raise ValidationError(_("A recovery reason is required."))
        payload = json.dumps([self.id, self.uuid, action, expected, target, request, reason],
                             separators=(",", ":"))
        digest = hashlib.sha256(payload.encode()).hexdigest()
        receipt = self.env[OPERATION].sudo().search([("operation_uuid", "=", key)], limit=1)
        if receipt:
            if (receipt.actor_device_id != actor or receipt.actor_user_id != self.env.user
                    or receipt.order_id != self or receipt.company_id != self.company_id
                    or receipt.session_id != self.session_id or receipt.config_id != self.config_id):
                raise AccessError(_("Operation unavailable."))
            if receipt.fingerprint != digest:
                raise ValidationError(_("Operation identifier reused with different input."))
            if action == "cancel" and not manager:
                source = self.env[REQUEST].sudo().search([("request_uuid", "=", request)])
                if source.source_device_id != actor:
                    raise AccessError(_("Manager rights required."))
            return receipt._outcome()

        pending = self._gt_pending()
        state = self.gt_handover_state
        if bool(pending) != (state == "handover_pending"):
            raise ValidationError(_("Inconsistent pending request."))
        if pending and (pending.source_device_id != self.gt_owner_device_id
                        or pending.source_user_id != self.gt_owner_user_id
                        or pending.order_uuid != self.uuid or pending.session_id != self.session_id
                        or pending.company_id != self.company_id or pending.config_id != self.config_id):
            raise ValidationError(_("Request no longer matches the order."))
        if action == "claim" and state != "unassigned":
            if state != "owned" or actor != self.gt_owner_device_id:
                raise ValidationError(_("Order already claimed."))
            self._gt_owner(actor)
        if action == "request":
            self._gt_owner(actor)
            if state != "owned":
                raise ValidationError(_("Another request is pending."))
        if request:
            if not pending or pending.request_uuid != request:
                raise ValidationError(_("Request is no longer pending."))
            if action == "cancel":
                if not manager:
                    self._gt_owner(actor)
            else:
                if pending.target_device_id != actor or pending.target_user_id != self.env.user:
                    raise AccessError(_("Designated receiver required."))
                if (pending.pending_revision != self.gt_revision
                        or (action == "accept" and pending.draft_digest != self._gt_draft_digest())):
                    raise ValidationError(_("Stale request. Cancel it and request again."))
                if pending.source_device_id not in peers or not self._gt_peer_valid(pending.source_device_id):
                    raise AccessError(_("Source authorization expired. Manager recovery required."))
        self._gt_revision_check(expected)
        destination = actor
        if target:
            destination = peers.filtered(lambda d: d.identifier == target)
            if destination == self.gt_owner_device_id or not self._gt_peer_valid(destination):
                raise AccessError(_("Ineligible destination."))
        try:
            with self.env.cr.savepoint():
                if action == "request":
                    pending = self.env[REQUEST]._record(
                        self, request_uuid=key, table_id=self.table_id.id, state="pending",
                        source_device_id=actor.id, source_user_id=self.env.uid,
                        target_device_id=destination.id, target_user_id=destination.user_id.id,
                        base_revision=expected, pending_revision=expected + 1,
                        draft_digest=self._gt_draft_digest(),
                        requested_at=fields.Datetime.now(), handover_note=reason,
                    )
                noop = action == "claim" and state == "owned"
                receipt = self.env[OPERATION]._record(
                    self, operation_uuid=key, actor_user_id=self.env.uid, actor_device_id=actor.id,
                    action=action, fingerprint=digest, resulting_revision=expected + int(not noop),
                    request_uuid=pending.request_uuid if pending else False,
                )
                if not noop:
                    self._gt_transition(action, pending, actor, destination, receipt, reason)
                return receipt._outcome()
        except UniqueViolation as exc:
            # A no-op claim need not update the order row. Its concurrent twin can
            # therefore collide on the receipt under repeatable read.
            if exc.diag.constraint_name == "gt_pos_handover_operation_unique_operation":
                raise ConcurrencyError("Concurrent handover receipt") from exc
            raise

    def _gt_transition(self, action, pending, actor=None, destination=None, receipt=None, reason=""):
        now = fields.Datetime.now()
        previous = self.gt_owner_device_id
        owner = previous
        state = "owned"
        assigned = self.gt_assigned_at
        kinds = [EVENTS[action]]
        if action == "request":
            state = "handover_pending"
        elif pending:
            resolution = {"accept": "accepted", "reject": "rejected"}.get(action, "cancelled")
            pending._resolve(resolution, self.env.uid, now, reason)
            if action in ("takeover", "close"):
                kinds.insert(0, "handover_cancelled")
        if action in ("claim", "accept", "takeover"):
            owner, assigned = destination, now
        elif action == "close":
            state, owner, assigned = "closed", self.env[DEVICE], False
        revision = self.gt_revision + 1
        details = dict(
            request_id=pending.id, actor_user_id=self.env.uid,
            actor_device_id=actor.id if actor else False,
            operation_id=receipt.id if receipt else False,
            previous_owner_device_id=previous.id, previous_owner_user_id=self.gt_owner_user_id.id,
            new_owner_device_id=owner.id, new_owner_user_id=owner.sudo().user_id.id,
            previous_state=self.gt_handover_state, new_state=state, previous_revision=self.gt_revision,
            resulting_revision=revision, event_timestamp=now, reason=reason,
        )
        self._gt_store({
            "gt_revision": revision, "gt_handover_state": state, "gt_assigned_at": assigned,
            "gt_owner_device_id": owner.id, "gt_owner_user_id": details["new_owner_user_id"],
        })
        for kind in kinds:
            self.env[EVENT]._record(self, event_type=kind, **details)
