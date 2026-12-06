"""Bind operations for the CLI and HTTP entry points."""

from . import ranger_notices, desk_visibility, detour_network, route_answers, ranger_handoff
from . import slip_pairing


def configure(db):
    ranger_notices.configure(db)
    desk_visibility.configure(db)
    route_answers.configure(db)
    ranger_handoff.configure(db)
    slip_pairing.configure(db)


ACTIONS = {
    "publish-source": ranger_notices.publish,
    "withdraw-source": ranger_notices.withdraw,
    "source-history": ranger_notices.history,
    "grant-desk": desk_visibility.grant,
    "desk-access": desk_visibility.inspect,
    "block-desk": desk_visibility.freeze,
    "desk-history": desk_visibility.history,
    "desk-version-status": desk_visibility.version_status,
    "preview-grant": desk_visibility.preview_change,
    "route-around-closures": detour_network.search,
    "explain-route-around-closures": detour_network.search_explain,
    "create-route-answer": route_answers.build,
    "read-answer": route_answers.read,
    "answer-metadata": route_answers.metadata,
    "answer-diff": route_answers.diff,
    "confirm-answer-digest": route_answers.confirm_digest,
    "queue-delivery": ranger_handoff.enqueue,
    "preview-delivery": ranger_handoff.preview,
    "acknowledge-delivery": ranger_handoff.acknowledge,
    "cancel-delivery": ranger_handoff.cancel,
    "delivery-history": ranger_handoff.history,
    "reconcile-deliveries": ranger_handoff.reconcile,
    "register-inquiry-slip": slip_pairing.register,
    "correct-inquiry-landmarks": slip_pairing.correct,
    "recommend-slip-pairs": slip_pairing.recommend,
    "read-slip-pairing": slip_pairing.read_pairing,
    "merge-slip-pair": slip_pairing.merge_pair,
    "inquiry-slip-history": slip_pairing.history,
}

# Permission checks and publication invalidation always use live state.
REPLAY_ACTIONS = {"publish-source", "withdraw-source", "grant-desk", "block-desk",
                  "register-inquiry-slip", "correct-inquiry-landmarks", "merge-slip-pair"}
