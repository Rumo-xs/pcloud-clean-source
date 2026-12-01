"""system 路由：单 bp 协议（discover_blueprints 按 bp_url_prefix 挂载）。"""
from .exit_check import bp, bp_url_prefix

__all__ = ['bp', 'bp_url_prefix']
