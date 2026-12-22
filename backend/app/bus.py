"""The one way in for events: store, then state, then whoever is listening."""

import logging
import threading
from collections.abc import Callable

from app.engine import Effect, apply, new_hotel_state
from app.events import Event
from app.store import EventStore

_log = logging.getLogger(__name__)

Subscriber = Callable[[Event, list[Effect]], None]


class Bus:
    def __init__(self, store: EventStore) -> None:
        self._store = store
        self.state = new_hotel_state()
        self._subscribers: dict[object, Subscriber] = {}
        # Requests run on several threads; events must be applied in stored order.
        self._lock = threading.Lock()

    def publish(self, event: Event) -> list[Effect]:
        """Store and apply the event; a duplicate does nothing.

        Subscribers run before this returns, inside the lock, so they see events
        in order and must not publish.
        """
        with self._lock:
            if not self._store.append(event):
                return []
            effects = apply(self.state, event)
            for notify in list(self._subscribers.values()):
                try:
                    notify(event, effects)
                except Exception:
                    # The event is already stored; the others must still hear it.
                    _log.exception("subscriber failed on event %s", event.id)
        return effects

    def subscribe(self, fn: Subscriber) -> Callable[[], None]:
        """Call fn for each new event until the returned function is called.

        fn runs inside the publish lock: it must not call publish (that would
        deadlock) and should return quickly.
        """
        key = object()
        self._subscribers[key] = fn

        def unsubscribe() -> None:
            self._subscribers.pop(key, None)

        return unsubscribe

    def replay(self) -> None:
        """Rebuild the state from the log, telling nobody."""
        with self._lock:
            state = new_hotel_state()
            for event in self._store.all():
                apply(state, event)
            self.state = state
