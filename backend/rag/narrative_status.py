"""Internal section diagnostics. Never supplies report prose or survey facts."""


def exception_kind(error):
    """Classify an escaped exception without requiring newer router telemetry."""
    # Working copies with richer provider telemetry keep that classification;
    # the committed API baseline need not import an unrelated router change.
    from backend.llm import router
    classify = getattr(router, "failure_kind", None)
    if callable(classify):
        return classify(error)
    import httpx
    if isinstance(error, (TimeoutError, httpx.TimeoutException)):
        return "TIMEOUT"
    if isinstance(error, httpx.TransportError):
        return "NETWORK"
    response = getattr(error, "response", None)
    status = getattr(response, "status_code", None)
    if status in (401, 403):
        return "AUTHENTICATION"
    if status == 429:
        return "RATE_LIMITED"
    if isinstance(error, (ValueError, TypeError)):
        return "MALFORMED_RESPONSE"
    return "PROVIDER_ERROR"


def failure_state(reason):
    value = str(reason or "")
    if value.startswith("OCR_"):
        return "OCR_FAILURE"
    if value.startswith(("SOURCE_", "MISSING_SOURCE")):
        return "MISSING_SOURCE_EVIDENCE"
    if "TRUNCAT" in value:
        return "TRUNCATED_RESPONSE"
    if "MALFORMED" in value or "EMPTY_AFTER_POSTPROCESSING" in value:
        return "MALFORMED_RESPONSE"
    if "VALIDATION" in value or "POSTPROCESSING" in value:
        return "VALIDATION_REJECTED"
    if "TIMEOUT" in value or "Timeout" in value:
        return "PROVIDER_TIMEOUT"
    return "PROVIDER_FAILURE"


def section_status(keys, made, failed, reasons):
    return {k: {"state": failure_state(reasons.get(k)) if k in failed else
                       "COMPLETE" if str(made.get(k) or "").strip() else "MISSING_SOURCE_EVIDENCE",
                "reason": reasons.get(k, "")} for k in keys}
