"""Central security audit plane: structured, tamper-evident security events.

This domain is the single coherent journal for security-relevant events
(authentication outcomes, authorization denials, approval lifecycle, guard
decisions, secret access).  It is deliberately NOT a request log: only
security-significant events are recorded here.
"""
