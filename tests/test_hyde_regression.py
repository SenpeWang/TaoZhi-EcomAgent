"""HyDE 回归：使用 RagPorts fake 验证向量生成，不访问数据库。"""
from __future__ import annotations

from taozhi.application.rag import query_expansion
from taozhi.domain.interfaces.rag import HydeSettings, RagPorts


class _Model:
    """模型端口桩。"""

    def chat(self, messages, *, tier="fast", system="", max_tokens=None):
        """返回假设性正文。"""
        return "这是一段用于检索的假设性商品资料正文，包含型号与参数。"

    def chat_json(self, messages, *, schema, tier="fast", system=""):
        """返回空结构化结果。"""
        return {}


class _Embedding:
    """嵌入端口桩。"""

    def encode(self, texts):
        """返回固定向量。"""
        return [[0.1, 0.2, 0.3] for _ in texts]


class _Usage:
    """用量记录器工厂桩。"""

    def for_job(self, conn, principal, job):
        """返回空用量记录器。"""
        return None


class _Trace:
    """诊断端口桩。"""

    def event(self, code, status, error=None):
        """记录诊断。"""
        return None


class _Tasks:
    """任务执行端口桩；HyDE 不使用。"""


class _Data:
    """RAG 数据访问端口桩；HyDE 不使用。"""


class _Execution:
    """RAG 任务执行端口桩；HyDE 不使用。"""


def test_hyde_returns_vector_when_prompt_available():
    """Prompt 可用且模型返回正文时应生成 HyDE 向量。"""
    ports = RagPorts(HydeSettings(True, 64, 200), _Model(), _Embedding(), _Usage(), _Trace(),
                     _Tasks(), _Data(), _Execution())
    assert query_expansion.build_hyde_vector("LX-21 支持多少瓦？", ports=ports, allowed=True) == [0.1, 0.2, 0.3]