"""중복 지급·환불 방지 (통합 DCD의 RequestGuard).

점유 기록을 거래와 같은 DB·같은 트랜잭션에 저장한다.
- 서버가 재시작돼도 같은 이체를 두 번 시작하지 않는다.
- TransactionService가 repository.atomic() 안에서 점유와 상태 변경을 함께 커밋하므로,
  점유 기록만 남고 상태는 바뀌지 않은 채 서버가 죽는 상황이 생기지 않는다.
"""
from __future__ import annotations

from abc import ABC, abstractmethod


class RequestGuard(ABC):
    @abstractmethod
    def claim_once(self, transaction_id: str, operation_type: str) -> bool:
        """처음 요청이면 True, 이미 점유된 요청이면 False."""


class SqlRequestGuard(RequestGuard):
    def __init__(self, repository) -> None:
        self._repo = repository
        with repository.lock:
            repository.connection.execute(
                """CREATE TABLE IF NOT EXISTS operation_claims (
                    transaction_id TEXT NOT NULL, operation_type TEXT NOT NULL,
                    PRIMARY KEY (transaction_id, operation_type))"""
            )
            repository.connection.commit()

    def close(self) -> None:
        """연결은 저장소가 소유하므로 여기서는 닫지 않는다."""

    def clear(self) -> None:
        """데모 초기화용."""
        with self._repo.lock:
            self._repo.connection.execute("DELETE FROM operation_claims")
            self._repo.commit_if_outside_atomic()

    def claim_once(self, transaction_id: str, operation_type: str) -> bool:
        with self._repo.lock:
            cur = self._repo.connection.execute(
                "INSERT INTO operation_claims VALUES (?, ?) ON CONFLICT DO NOTHING", (transaction_id, operation_type)
            )
            self._repo.commit_if_outside_atomic()  # atomic() 안이면 상태 저장과 함께 커밋
            return cur.rowcount == 1


# Existing local QAS entrypoints keep their public import name.
SqliteRequestGuard = SqlRequestGuard
