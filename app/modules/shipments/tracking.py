import secrets


class TrackingIdGenerator:
    @staticmethod
    def generate() -> str:
        """Generate an opaque identifier; the repository enforces uniqueness."""
        return f"MVX-{secrets.token_hex(16).upper()}"
