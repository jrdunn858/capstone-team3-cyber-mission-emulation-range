
from typing import Protocol


class RangeLifecycle(Protocol):
    """Interface for managing target environment lifecycles."""

    def create(
        self,
        range_id: str,
        profile: str = "baseline",
        replicas: int = 1,
    ) -> dict:
        """Create an environment without starting its targets."""
        ...

    def start(self, range_id: str) -> dict:
        """Start a previously created or stopped environment."""
        ...

    def stop(self, range_id: str) -> dict:
        """Stop an environment while preserving its containers."""
        ...

    def destroy(self, range_id: str) -> dict:
        """Remove an environment and its managed resources."""
        ...
