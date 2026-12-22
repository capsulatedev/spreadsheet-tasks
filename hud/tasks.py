"""The HUD taskset: one row per task, no arguments (`hud sync tasks <taskset> tasks.py`)."""

from __future__ import annotations

from env import env

tasks = [template() for template in env.tasks.values()]
