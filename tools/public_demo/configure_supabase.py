"""Prompt for the demo DB password over an interactive SSH session, never in chat."""

import argparse
import getpass
import json
import os
import shlex
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

BASE = Path("/home/tmluser2/escrow-public-demo-20261203")
HOST = "aws-0-ap-northeast-2.pooler.supabase.com"
USER = "postgres.ickzxfujtecrvbqkrgij"


class SetupCheckError(RuntimeError):
    """A setup diagnostic containing only explicitly safe, fixed messages."""


def verify_client_tls(connection):
    # pg_stat_ssl describes the pooler -> Postgres connection, not our TLS session.
    # libpq checks our actual client -> pooler connection instead.
    if not connection.pgconn.ssl_in_use:
        raise SetupCheckError("앱과 Supabase 사이의 TLS 연결을 확인하지 못했습니다.")


def verify_connection(connection):
    verify_client_tls(connection)
    # Poolers can ignore startup options: set and check the actual transaction.
    with connection.transaction():
        connection.execute("SET TRANSACTION READ ONLY")
        connection.execute("SET LOCAL statement_timeout = '10s'")
        if connection.execute("SHOW transaction_read_only").fetchone() != ("on",):
            raise SetupCheckError(
                "확인용 트랜잭션을 읽기 전용으로 설정하지 못했습니다."
            )
        if connection.execute("SELECT 1").fetchone() != (1,):
            raise SetupCheckError(
                "DB 연결은 됐지만 테스트 조회 결과가 예상과 다릅니다."
            )
        version_row = connection.execute("SHOW server_version").fetchone()
        if version_row is None or not version_row[0]:
            raise SetupCheckError(
                "연결은 됐지만 PostgreSQL 버전을 확인하지 못했습니다."
            )
    return version_row[0]


def write_private_json(path, value):
    """Replace a configuration atomically without exposing it through permissions."""
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", dir=path.parent, prefix=".supabase-", delete=False
        ) as stream:
            temporary = Path(stream.name)
            os.fchmod(stream.fileno(), 0o600)
            json.dump(value, stream, indent=2)
            stream.write("\n")
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def configure_on_server():
    import psycopg

    certificate = BASE / "runtime/prod-ca-2021.crt"
    if not certificate.is_file():
        raise RuntimeError("서버의 Supabase 인증서 파일이 없습니다.")
    print("Supabase DB 연결 설정 — 기존 공개 데모와 데이터는 유지됩니다.")
    print("프로젝트를 만들 때 저장한 Database Password를 입력하세요.")
    password = getpass.getpass("DB 비밀번호 (입력해도 화면에 표시되지 않음): ")
    if not password:
        raise ValueError("빈 비밀번호는 저장하지 않습니다.")
    settings = {
        "host": HOST,
        "port": 5432,
        "dbname": "postgres",
        "user": USER,
        "password": password,
        "sslmode": "verify-full",
        "sslrootcert": str(certificate),
        "connect_timeout": 15,
    }
    # Only read queries are permitted during this setup check.
    with psycopg.connect(
        host=settings["host"],
        port=settings["port"],
        dbname=settings["dbname"],
        user=settings["user"],
        password=settings["password"],
        sslmode=settings["sslmode"],
        sslrootcert=settings["sslrootcert"],
        connect_timeout=settings["connect_timeout"],
        autocommit=True,
    ) as connection:
        verify_client_tls(connection)
        # Authentication has succeeded. Keep credentials private even if a later
        # diagnostic fails, so the operator can retry without asking for them again.
        write_private_json(BASE / "supabase.json", settings)
        print("DB 로그인 성공. 접속 정보를 서버에 비공개 파일로 저장했습니다.")
        version = verify_connection(connection)
    write_private_json(
        BASE / "supabase-connection-check.json",
        {
            "at": datetime.now(UTC).isoformat(),
            "connected": True,
            "tls_certificate_verified": True,
            "host": HOST,
            "user": USER,
            "postgres_version": version,
            "check_read_only": True,
            "application_migrated": False,
        },
    )
    print("DB 연결 확인 완료. 접속 정보를 서버에 600 권한으로 저장했습니다.")
    print("기존 앱은 아직 SQLite를 사용합니다. 다음은 테이블 구성과 데이터 이전입니다.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print("맥북 터미널에서 직접 실행하세요. 비밀번호를 파이프로 전달하지 마세요.")
        return 1
    if not args.server:
        command = shlex.join(
            [
                str(BASE / "python-runtime"),
                str(BASE / "source/tools/public_demo/configure_supabase.py"),
                "--server",
            ]
        )
        return subprocess.run(
            ["ssh", "-t", "tml-server", command], check=False
        ).returncode
    try:
        configure_on_server()
    except (KeyboardInterrupt, EOFError):
        print("\n입력을 취소했습니다.")
        return 1
    except SetupCheckError as error:
        print("연결 검사 실패:", str(error))
        return 1
    except Exception as error:  # noqa: BLE001 -- CLI boundary must redact all DB errors.
        # Database exceptions can contain connection details; never print their text.
        print(
            "연결 또는 설정 저장에 실패했습니다. 비밀번호는 화면에 출력하지 않습니다."
        )
        print("오류 종류:", type(error).__name__)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
