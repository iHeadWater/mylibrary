"""主题素材索引：人工主题目录与自动生成视图。

边界见任务设计 ``.trellis/tasks/12-01-multimedia-theme-ingest/design.md``：
本包只写 ``<产物根>/topics/_generated/``，不碰 ``themes/``、``reading/``、``cards/``。
"""

from __future__ import annotations

__all__ = ["config"]