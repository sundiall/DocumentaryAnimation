import logging
from typing import Any, Callable, Coroutine, Dict, Optional
from .config import CREDIT_AUTO_APPROVE_UNDER_USD

logger = logging.getLogger("credit_guard")

class PendingApproval:
    def __init__(
        self,
        approval_id: str,
        action_name: str,
        cost_usd: float,
        description: str,
        payload: Dict[str, Any]
    ):
        self.approval_id = approval_id
        self.action_name = action_name
        self.cost_usd = cost_usd
        self.description = description
        self.payload = payload
        self.status = "pending"  # "pending", "approved", "local_fallback", "rejected"

class CreditGuard:
    def __init__(self, threshold_usd: float = CREDIT_AUTO_APPROVE_UNDER_USD):
        self.threshold_usd = threshold_usd
        self.pending_approvals: Dict[str, PendingApproval] = {}

    def requires_approval(self, cost_usd: float) -> bool:
        return cost_usd > self.threshold_usd

    def register_approval(
        self,
        approval_id: str,
        action_name: str,
        cost_usd: float,
        description: str,
        payload: Dict[str, Any]
    ) -> PendingApproval:
        item = PendingApproval(
            approval_id=approval_id,
            action_name=action_name,
            cost_usd=cost_usd,
            description=description,
            payload=payload
        )
        self.pending_approvals[approval_id] = item
        return item

    def get_approval_card(self, item: PendingApproval) -> Dict[str, Any]:
        """
        Builds the Telegram message and inline keyboard markup for user approval.
        """
        text = (
            f"⚠️ <b>Aprobación de Créditos Requerida</b>\n\n"
            f"<b>Acción:</b> {item.action_name}\n"
            f"<b>Costo Estimado:</b> ${item.cost_usd:.2f} USD\n"
            f"<b>Detalle:</b> {item.description}\n\n"
            f"¿Deseas autorizar esta llamada de API o prefieres generar con el modelo local en ComfyUI / edge-tts sin costo?"
        )
        markup = {
            "inline_keyboard": [
                [
                    {"text": f"✅ Aprobar (${item.cost_usd:.2f})", "callback_data": f"credit_approve:{item.approval_id}"},
                    {"text": "💻 Usar Local (Gratis)", "callback_data": f"credit_local:{item.approval_id}"}
                ],
                [
                    {"text": "❌ Cancelar", "callback_data": f"credit_cancel:{item.approval_id}"}
                ]
            ]
        }
        return {"text": text, "reply_markup": markup}

    def resolve(self, approval_id: str, resolution: str) -> Optional[PendingApproval]:
        if approval_id in self.pending_approvals:
            item = self.pending_approvals[approval_id]
            item.status = resolution
            return item
        return None
