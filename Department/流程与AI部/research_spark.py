"""DGX Spark completion for the same evidence-bound prompt as the default research model."""

import requests

from core import dashboard_spark as spark


class SparkUnavailable(Exception):
    """Only safe, user-facing descriptions belong in this exception."""


def configured():
    return bool(spark.configured_key())


def complete(messages):
    key = spark.configured_key()
    if not key:
        raise SparkUnavailable("DGX Spark 尚未配置，请切换到默认模型或联系管理员。")
    # One call, no model discovery or automatic retry on the critical path.
    payload = {
        "model": spark.MODEL,
        "messages": messages,
        "stream": False,
        "temperature": 0.1,
        "max_tokens": 3200,
        "reasoning_effort": "low",
        "response_format": {"type": "json_object"},
    }
    try:
        with requests.Session() as client:
            client.trust_env = False
            response = client.post(
                spark.BASE_URL + "/chat/completions",
                headers={"Authorization": "Bearer " + key},
                json=payload,
                timeout=(8, 120),
                allow_redirects=False,
            )
            if response.status_code in (401, 403):
                raise SparkUnavailable("DGX Spark 鉴权失败，请联系管理员检查配置。")
            if response.status_code == 429:
                raise SparkUnavailable("DGX Spark 正忙，请稍后重试或切换模型。")
            if response.status_code in (400, 413):
                raise SparkUnavailable("DGX Spark 无法处理本次输入，请缩小资料范围后重试。")
            if response.status_code != 200:
                raise SparkUnavailable("DGX Spark 暂不可用，请稍后重试或切换模型。")
            choice = response.json()["choices"][0]
            content = choice["message"]["content"]
            if choice.get("finish_reason") == "length" or not isinstance(content, str) or not content.strip():
                raise SparkUnavailable("DGX Spark 未返回完整分析，请缩小资料范围后重试。")
            return content
    except requests.Timeout as exc:
        raise SparkUnavailable("DGX Spark 响应超时，请重试或切换模型。") from exc
    except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
        raise SparkUnavailable("DGX Spark 返回格式异常，请重试或切换模型。") from exc
    except requests.RequestException as exc:
        raise SparkUnavailable("暂时无法连接 DGX Spark，请重试或切换模型。") from exc
