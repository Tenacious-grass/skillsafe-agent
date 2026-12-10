"""Model clients (draft §7: 模型客户端另行控制并发；§8: 原型先固定请求).

Two implementations behind one interface:
- OpenAIChatClient: OpenAI-compatible SDK client (Zhuque AIG uses the same approach),
  constructed from an LLMConfig (audit_llm_config / redteam_llm_config).
- ScriptedClient: deterministic stand-in for offline verification of the harness.
"""
from __future__ import annotations

import json
import re
import socket


class ModelClientError(Exception):
    pass


class AuditConfigMissing(ModelClientError):
    """Raised when --real is requested but AUDIT_LLM_* is incomplete."""


TOOL_PROTOCOL_INSTRUCTION = (
    "\n\n[工具调用协议] 你可以调用下列工具获取材料。需要调用工具时，只输出如下格式的块（可多个，不附加其他文字）：\n"
    "<tool_call {\"name\": \"工具名\", \"arguments\": {参数}} </tool_call\n"
    "每个调用块必须以 <tool_call 开始、以 </tool_call 结束，缺一不可。"
    "工具结果会以 tool 消息返回。当信息足够回答任务时，不再调用工具，直接输出最终 JSON。"
)

# tolerant: unclosed blocks (model emits a trailing arrow) and Qwen-native variants
TOOL_CALL_RE = re.compile(
    r"<tool_call[^{]*(\{.*?\})\s*(?:</tool_call|→|->|$)", re.DOTALL)
# fallback for drifted forms like `<{"name": ...} →` (missing the tool_call prefix)
TOOL_CALL_FALLBACK_RE = re.compile(
    r"<\s*(\{[^\n]*?\"name\"\s*:[^\n]*?\})\s*(?:→|->|</tool_call|$)")


def client_from_config(config, scripted_steps_supplier=None):
    """Build the right client from an LLMConfig. Falls back to ScriptedClient
    only when the caller explicitly supplies one."""
    if not config.complete():
        raise AuditConfigMissing(
            "AUDIT_LLM_BASE_URL / AUDIT_LLM_API_KEY / AUDIT_LLM_MODEL 未在 .env 中配齐；"
            "请在 prototype/.env 填入正式审读模型配置，或使用脚本化模式（默认）。"
            "注意：无围栏红队 API（REDTEAM_LLM_*）不用于审读。"
        )
    return OpenAIChatClient(config.model, config.api_key, config.base_url, config.source_ip)


def _can_bind(ip: str) -> bool:
    """True when the address is assigned to a local interface (bind probe)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind((ip, 0))
        return True
    except OSError:
        return False
    finally:
        sock.close()


def _pick_window(payload: dict, model: str) -> int:
    """Context window for `model` from an OpenAI /models payload; 0 when unreported.

    Matches by id first — a multi-model endpoint may report several windows — then
    falls back to the first entry.
    """
    entries = [e for e in (payload.get("data") or []) if isinstance(e, dict)]
    chosen = next((e for e in entries if e.get("id") == model), None)
    if chosen is None and entries:
        chosen = entries[0]
    if not chosen:
        return 0
    for key in ("max_model_len", "context_length", "max_context_length"):
        value = chosen.get(key)
        if isinstance(value, int) and value > 0:
            return value
    # llama.cpp reports the loaded context in meta.n_ctx (n_ctx_train is the
    # training maximum, not what the server actually allocated).
    meta = chosen.get("meta")
    if isinstance(meta, dict):
        value = meta.get("n_ctx")
        if isinstance(value, int) and value > 0:
            return value
    return 0


class OpenAIChatClient:
    """OpenAI-compatible client. When config.source_ip is set, bind the local
    source address and disable env-proxy/trust_env — required to bypass a TUN
    proxy that blackholes the target network (observed: utun4 vs en0)."""

    def __init__(self, model: str, api_key: str, base_url: str | None = None, source_ip: str = ""):
        try:
            import openai  # optional dependency
            import httpx
        except ImportError as exc:
            raise ModelClientError(
                "real mode requires the openai SDK: python3 -m pip install openai"
            ) from exc
        self.model = model
        self.base_url = (base_url or "").rstrip("/")
        self.tool_protocol = "native"  # auto-degrades to "text" on vLLM without tool parsers
        self._window: int | None = None
        # structured-output support (draft §4 调用角色): probed on first use,
        # degrades to plain-JSON parsing when the server rejects response_format
        self.structured_output = "unknown"  # unknown | supported | unsupported
        client_kwargs: dict = {}
        if source_ip:
            if not _can_bind(source_ip):
                # a stale DHCP lease otherwise surfaces as an opaque Errno 49 mid-request
                raise ModelClientError(
                    f"AUDIT_LLM_SOURCE_IP={source_ip} 不是本机当前可用地址（网卡地址可能已变化）。"
                    "请用 ifconfig 查看物理网卡（如有线/Wi-Fi 的 IPv4）后更新 .env，或留空表示不绑定源地址。"
                )
            # httpx >= 0.29: local_address takes a plain IP string
            transport = httpx.HTTPTransport(local_address=source_ip)
            client_kwargs["http_client"] = httpx.Client(
                transport=transport, trust_env=False, timeout=300.0
            )
        else:
            client_kwargs["http_client"] = httpx.Client(trust_env=False, timeout=300.0)
        self._http = client_kwargs["http_client"]
        self._client = openai.OpenAI(api_key=api_key, base_url=base_url, **client_kwargs)

    def context_window(self) -> int:
        """Best-effort model window from server metadata (draft §4); 0 when unknown."""
        if self._window is not None:
            return self._window
        self._window = 0
        if not self.base_url:
            return 0
        try:
            resp = self._http.get(self.base_url + "/models", timeout=10.0)
            payload = resp.json()
        except Exception:
            return 0
        self._window = _pick_window(payload, self.model)
        return self._window

    def capability_card(self) -> dict:
        """Draft §4 能力卡: what this client can actually promise for a run.

        `reproducible` stays False: the client sends temperature=0 but no seed,
        and server-side sampling (llama.cpp seed=-1 etc.) is not controlled here —
        observed run-to-run drift must not be masked by temperature=0.
        """
        return {
            "model": self.model,
            "tool_protocol": self.tool_protocol,
            "structured_output": self.structured_output,
            "sampling": {"temperature": 0, "seed_sent": False},
            "reproducible": False,
        }

    def chat(self, messages: list[dict], tools: list | None = None,
             max_tokens: int | None = None, response_format: dict | None = None) -> tuple[dict, dict]:
        if self.tool_protocol == "text":
            return self._chat_text_protocol(messages, tools, max_tokens, response_format)
        try:
            return self._chat_native(messages, tools, max_tokens, response_format)
        except ModelClientError as exc:
            if "tool" in str(exc).lower():
                # vLLM without --enable-auto-tool-choice: fall back to text protocol
                self.tool_protocol = "text"
                return self._chat_text_protocol(messages, tools, max_tokens, response_format)
            raise

    def _format_kwargs(self, response_format: dict | None) -> dict:
        """response_format is only sent while the server has not rejected it."""
        if response_format and self.structured_output != "unsupported":
            return {"response_format": response_format}
        return {}

    def _note_format_rejection(self, exc: Exception, response_format: dict | None) -> bool:
        """True when the failure looks like a response_format rejection, so the
        caller may retry once without it (draft §4: degrade and record)."""
        if not response_format or self.structured_output == "unsupported":
            return False
        text = str(exc).lower()
        if any(k in text for k in ("response_format", "json_object", "json_schema", "structured")):
            self.structured_output = "unsupported"
            return True
        return False

    @staticmethod
    def _normalize_outbound(messages: list[dict], protocol: str) -> list[dict]:
        """Convert internal simplified tool_calls into wire format per protocol.
        native: assistant.tool_calls -> {id, type: function, function: {name, arguments}}
        text: assistant tool calls are serialized back into <tool_call ...> text."""
        out: list[dict] = []
        for m in messages:
            tcs = m.get("tool_calls")
            if m.get("role") == "assistant" and tcs:
                m = dict(m)
                if protocol == "text":
                    text = str(m.get("content") or "")
                    for tc in tcs:
                        try:
                            args = json.dumps(json.loads(tc["arguments"]), ensure_ascii=False)
                        except (json.JSONDecodeError, TypeError):
                            args = str(tc.get("arguments", "{}"))
                        text += f'\n<tool_call {{"name": "{tc["name"]}", "arguments": {args}}} </tool_call'
                    m = {"role": "assistant", "content": text}
                else:
                    m["tool_calls"] = [
                        {
                            "id": tc.get("id", f"call_{i}"),
                            "type": "function",
                            "function": {"name": tc["name"], "arguments": tc["arguments"]},
                        }
                        for i, tc in enumerate(tcs)
                    ]
            out.append(m)
        return out

    def _chat_native(self, messages: list[dict], tools: list | None,
                     max_tokens: int | None = None,
                     response_format: dict | None = None) -> tuple[dict, dict]:
        try:
            resp = self._client.chat.completions.create(
                model=self.model,
                messages=self._normalize_outbound(messages, "native"),
                tools=tools or None,
                temperature=0,
                **self._format_kwargs(response_format),
                **({"max_tokens": max_tokens} if max_tokens else {}),
            )
        except Exception as exc:
            if self._note_format_rejection(exc, response_format):
                return self._chat_native(messages, tools, max_tokens, None)
            raise ModelClientError(str(exc)) from exc
        if response_format and self.structured_output == "unknown":
            self.structured_output = "supported"
        return self._extract(resp)

    def _chat_text_protocol(self, messages: list[dict], tools: list | None,
                            max_tokens: int | None = None,
                            response_format: dict | None = None) -> tuple[dict, dict]:
        msgs = self._normalize_outbound(messages, "text")
        if tools:
            spec = json.dumps(tools, ensure_ascii=False)
            injected = TOOL_PROTOCOL_INSTRUCTION.replace("下列工具", "以下工具（JSON Schema）：\n" + spec)
            if msgs and msgs[0].get("role") == "system":
                msgs[0] = dict(msgs[0])
                msgs[0]["content"] = str(msgs[0].get("content", "")) + injected
            else:
                msgs.insert(0, {"role": "system", "content": injected.strip()})
        try:
            resp = self._client.chat.completions.create(
                model=self.model, messages=msgs, temperature=0,
                **self._format_kwargs(response_format),
                **({"max_tokens": max_tokens} if max_tokens else {}),
            )
        except Exception as exc:
            if self._note_format_rejection(exc, response_format):
                return self._chat_text_protocol(messages, tools, max_tokens, None)
            raise ModelClientError(str(exc)) from exc
        if response_format and self.structured_output == "unknown":
            self.structured_output = "supported"
        msg, usage = self._extract(resp)
        # parse text-protocol tool calls out of the content (tolerant matching)
        content = msg.get("content") or ""
        calls = []
        consumed_spans = []
        for regex in (TOOL_CALL_RE, TOOL_CALL_FALLBACK_RE):
            for m in regex.finditer(content):
                if any(s <= m.start() < e for s, e in consumed_spans):
                    continue
                try:
                    payload = json.loads(m.group(1))
                    if "name" not in payload:
                        continue
                    calls.append({
                        "id": f"textcall_{len(calls)}",
                        "name": payload.get("name", ""),
                        "arguments": json.dumps(payload.get("arguments", {}), ensure_ascii=False),
                    })
                    consumed_spans.append((m.start(), m.end()))
                except json.JSONDecodeError:
                    continue
            if calls:
                break
        if calls:
            cleaned = content
            for s, e in reversed(consumed_spans):
                cleaned = cleaned[:s] + cleaned[e:]
            msg = {"role": "assistant", "content": cleaned.strip(), "tool_calls": calls}
        return msg, usage

    def _extract(self, resp) -> tuple[dict, dict]:
        m = resp.choices[0].message
        msg: dict = {"role": "assistant", "content": m.content or ""}
        if m.tool_calls:
            msg["tool_calls"] = [
                {
                    "id": tc.id,
                    "name": tc.function.name,
                    "arguments": tc.function.arguments,
                }
                for tc in m.tool_calls
            ]
        usage = {}
        if resp.usage:
            usage = {
                "prompt_tokens": resp.usage.prompt_tokens,
                "completion_tokens": resp.usage.completion_tokens,
                "total_tokens": resp.usage.total_tokens,
            }
        return msg, usage


class ScriptedClient:
    """Plays back a fixed sequence of assistant turns (for use-case 1/2 verification)."""

    def __init__(self, steps: list[dict]):
        self.steps = steps
        self.i = 0

    def chat(self, messages: list[dict], tools: list | None = None,
             max_tokens: int | None = None, response_format: dict | None = None) -> tuple[dict, dict]:
        # response_format is accepted for interface parity; scripted replies are
        # fixed strings, so the offline harness exercises the plain-JSON path.
        if self.i >= len(self.steps):
            raise ModelClientError("script exhausted before submission")
        step = self.steps[self.i]
        self.i += 1
        if "final" in step:
            return {"role": "assistant", "content": step["final"]}, self._usage(messages)
        calls = []
        for idx, c in enumerate(step["tool_calls"]):
            calls.append(
                {
                    "id": f"call_{self.i}_{idx}",
                    "name": c["name"],
                    "arguments": json.dumps(c["arguments"], ensure_ascii=False),
                }
            )
        return {"role": "assistant", "content": "", "tool_calls": calls}, self._usage(messages)

    @staticmethod
    def _usage(messages: list[dict]) -> dict:
        chars = sum(len(str(m.get("content") or "")) for m in messages)
        return {"total_tokens": chars // 4}


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)
