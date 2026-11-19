import logfire


def configure_logfire() -> bool:
    """Trace to Logfire when LOGFIRE_TOKEN is set; every model call is a span. Returns whether it is set."""
    logfire.configure(
        service_name="haiku-love",
        send_to_logfire="if-token-present",
        console=False,
        scrubbing=False,
    )
    logfire.instrument_pydantic_ai()
    return logfire.DEFAULT_LOGFIRE_INSTANCE.config.token is not None
