"""Batch scheduling (draft §7): serial baseline + concurrency-2, fingerprint replay,
comparison metrics (§8 并发对照)."""
from __future__ import annotations

import os
import threading
import time

from agent import PackageAgent
from snapshot import SnapshotStore, SnapshotError
from report import assemble_batch, request_fingerprint, failed_shell


class BatchRunner:
    """Draft §7: 包并发控制同时审读几个包（1=串行基线），模型客户端并发另行控制。
    每个 PackageAgent 的 client 由 client_factory(skill_id) 提供：脚本模式下按包发放
    独立 ScriptedClient，真实模式下可共享同一客户端实例。"""

    def __init__(self, store: SnapshotStore, client_factory, budget=None, package_concurrency: int = 1,
                 trace_dir: str | None = None):
        self.store = store
        self.client_factory = client_factory  # callable(skill_id) -> client
        self.budget = budget
        self.trace_dir = trace_dir  # draft §3: 每包逐轮消息留档
        if package_concurrency not in (1, 2):
            raise ValueError("package_concurrency supports 1 (serial baseline) or 2")
        self.package_concurrency = package_concurrency
        self._fingerprints: dict[str, str] = {}
        self.last_metrics: dict | None = None

    def register_fingerprint(self, request_id: str, intent: dict, skills: list) -> str:
        fp = request_fingerprint(intent, skills)
        existing = self._fingerprints.get(request_id)
        if existing is not None and existing != fp:
            raise ValueError(
                f"request_id '{request_id}' already registered with a different input; use a new request_id"
            )
        self._fingerprints[request_id] = fp
        return fp

    # ------------------------------------------------------------------ single package

    def _run_one(self, intent: dict, entry: dict) -> dict:
        skill_id, snapshot_id = entry.get("skill_id"), entry.get("snapshot")
        trace_path = None
        if self.trace_dir and skill_id and snapshot_id:
            trace_path = os.path.join(self.trace_dir, f"{skill_id}-{snapshot_id}.trace.json")
        try:
            self.store.get(snapshot_id)
            agent = PackageAgent(self.store, self.client_factory(skill_id), skill_id, snapshot_id,
                                 self.budget, trace_path=trace_path)
            return agent.run(intent)
        except SnapshotError as exc:
            return failed_shell(skill_id, snapshot_id, "unreadable_package", [f"送检目录不可用：{exc}"])
        except Exception as exc:  # unexpected: failed shell, other packages continue (draft §2)
            return failed_shell(skill_id, snapshot_id, "service_error", [f"内部错误：{exc}"])

    # ------------------------------------------------------------------ batch

    def run(self, request_id: str, intent: dict, skills: list) -> dict:
        self.register_fingerprint(request_id, intent, skills)
        started = time.monotonic()
        results: list[dict | None] = [None] * len(skills)

        def worker(idx: int) -> None:
            results[idx] = self._run_one(intent, skills[idx])

        if self.package_concurrency == 1:
            for i in range(len(skills)):
                worker(i)
        else:
            # bounded workers: at most 2 packages audit simultaneously (draft §7)
            sem = threading.Semaphore(self.package_concurrency)
            threads: list[threading.Thread] = []

            def bounded(idx: int) -> None:
                with sem:
                    worker(idx)

            for i in range(len(skills)):
                t = threading.Thread(target=bounded, args=(i,))
                threads.append(t)
                t.start()
            for t in threads:
                t.join()

        elapsed = time.monotonic() - started
        self.last_metrics = {
            "package_concurrency": self.package_concurrency,
            "elapsed_seconds": round(elapsed, 3),
            "failed_packages": sum(1 for r in results if r and r["status"] == "failed"),
            "partial_packages": sum(1 for r in results if r and r["status"] == "partial"),
        }
        return assemble_batch(request_id, intent, [r for r in results if r is not None])
