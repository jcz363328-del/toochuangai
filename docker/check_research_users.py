"""Read-only deployment check. Never print keys, ciphertext, profiles or SQL errors."""

import json
import sys
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from flask import Flask

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root if (root / "secret_settings.py").exists() else Path("/app")))

from Department.流程与AI部.research_workbench import transaction


def check(db):
    # This script also works with the existing single-container image, before
    # the more detailed workbench API errors have been deployed.
    if not db.key:
        print("RESEARCH_KEY_MISSING：当前进程未读取到 RESEARCH_DATA_KEY。")
        return 2
    if db.key[:1] in (b"'", b'"') or db.key[-1:] in (b"'", b'"'):
        print("RESEARCH_KEY_INVALID：环境变量含引号，请检查 Compose 的 raw 配置文件。")
        return 2
    try:
        cipher = Fernet(db.key)
    except ValueError:
        print("RESEARCH_KEY_INVALID：密钥格式不正确，请恢复原配置，保留末尾等号。")
        return 2

    db.run("SELECT profile_cipher FROM dbo.research_users WHERE merged_into IS NULL")
    total = failed = malformed = 0
    while batch := db.cursor.fetchmany(100):
        for row in batch:
            total += 1
            try:
                data = cipher.decrypt(bytes(row["profile_cipher"]))
            except InvalidToken:
                failed += 1
                continue
            try:
                if not isinstance(json.loads(data), dict):
                    malformed += 1
            except (ValueError, UnicodeError):
                malformed += 1
    print(f"有效档案 {total}，解密失败 {failed}，内容格式异常 {malformed}。")
    if not total:
        print("EMPTY：当前数据库没有未合并的用户档案，请核对业务库。")
        return 3
    if failed == total:
        print("RESEARCH_DECRYPT_FAILED：请先核对业务库和导入时使用的原密钥。")
        return 4
    if failed or malformed:
        print("PARTIAL：部分档案异常，请核对各批次密钥及数据完整性，勿直接覆盖。")
        return 5
    print("OK：当前密钥可读取全部有效档案。若列表仍失败，请检查列表查询日志。")
    return 0


def main():
    try:
        with Flask(__name__).app_context(), transaction() as db:
            return check(db)
    except Exception as exc:
        print(f"CHECK_FAILED：{type(exc).__name__}，请核对数据库连接、表结构和读取权限。")
        return 1


if __name__ == "__main__":
    sys.exit(main())
