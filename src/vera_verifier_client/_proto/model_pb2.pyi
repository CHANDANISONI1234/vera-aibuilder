from google.protobuf.internal import containers as _containers
from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from collections.abc import Iterable as _Iterable
from typing import ClassVar as _ClassVar, Optional as _Optional

DESCRIPTOR: _descriptor.FileDescriptor

class CheckActionRequest(_message.Message):
    __slots__ = ("request_id", "action_type", "params_json", "facts_json", "rules_json")
    REQUEST_ID_FIELD_NUMBER: _ClassVar[int]
    ACTION_TYPE_FIELD_NUMBER: _ClassVar[int]
    PARAMS_JSON_FIELD_NUMBER: _ClassVar[int]
    FACTS_JSON_FIELD_NUMBER: _ClassVar[int]
    RULES_JSON_FIELD_NUMBER: _ClassVar[int]
    request_id: str
    action_type: str
    params_json: str
    facts_json: str
    rules_json: str
    def __init__(self, request_id: _Optional[str] = ..., action_type: _Optional[str] = ..., params_json: _Optional[str] = ..., facts_json: _Optional[str] = ..., rules_json: _Optional[str] = ...) -> None: ...

class CheckActionResponse(_message.Message):
    __slots__ = ("request_id", "decision", "reason_code", "explanation", "blocking_rule_ids", "approval_rule_ids", "engine_verdicts_json", "error_code", "error_message", "rule_set_hash", "latency_ms")
    REQUEST_ID_FIELD_NUMBER: _ClassVar[int]
    DECISION_FIELD_NUMBER: _ClassVar[int]
    REASON_CODE_FIELD_NUMBER: _ClassVar[int]
    EXPLANATION_FIELD_NUMBER: _ClassVar[int]
    BLOCKING_RULE_IDS_FIELD_NUMBER: _ClassVar[int]
    APPROVAL_RULE_IDS_FIELD_NUMBER: _ClassVar[int]
    ENGINE_VERDICTS_JSON_FIELD_NUMBER: _ClassVar[int]
    ERROR_CODE_FIELD_NUMBER: _ClassVar[int]
    ERROR_MESSAGE_FIELD_NUMBER: _ClassVar[int]
    RULE_SET_HASH_FIELD_NUMBER: _ClassVar[int]
    LATENCY_MS_FIELD_NUMBER: _ClassVar[int]
    request_id: str
    decision: str
    reason_code: str
    explanation: str
    blocking_rule_ids: _containers.RepeatedScalarFieldContainer[str]
    approval_rule_ids: _containers.RepeatedScalarFieldContainer[str]
    engine_verdicts_json: str
    error_code: str
    error_message: str
    rule_set_hash: str
    latency_ms: int
    def __init__(self, request_id: _Optional[str] = ..., decision: _Optional[str] = ..., reason_code: _Optional[str] = ..., explanation: _Optional[str] = ..., blocking_rule_ids: _Optional[_Iterable[str]] = ..., approval_rule_ids: _Optional[_Iterable[str]] = ..., engine_verdicts_json: _Optional[str] = ..., error_code: _Optional[str] = ..., error_message: _Optional[str] = ..., rule_set_hash: _Optional[str] = ..., latency_ms: _Optional[int] = ...) -> None: ...
