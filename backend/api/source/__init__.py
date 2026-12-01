"""backend.api.source —— 外部影视源域（协议 v1，协议规范见 docs/）。

定位：影视库「侧载外部网络影视源」的宿主侧门面。**零内置适配模块** ——
不再为每个插件写一份 `plugins/<id>.py`，而是把
"第三方按规范实现即可接入"落成一套通用适配层：

    backend/core/core/source_host/     通用适配层（无 flask）
      protocol.py   方法表 / 错误码 / 超时 / 三路能力交集
      manifest.py   v1 插件发现 + plugin.json 解析（transport / 字典式 capabilities）
      transport_stdio.py  NDJSON 帧 + 进程生命周期 + 按 id 归位响应
      session.py    单插件会话：握手 / 调用 / 熔断 / 预热
      pool.py       会话池 + 空闲回收
      validator.py  契约归一（拒脏数据，避免幽灵字段污染 UI）

    backend/api/source/routes/         HTTP 门面（flask 只在这一层）
    backend/api/source/services/       可见性（内容分级）/ 用户偏好 / 源描述

与 `backend/api/plugin` 的分工：plugin 域管 **legacy CLI 插件**（argv + `--json`
单 JSON 信封，各插件的内置适配见其 head.json 的 adapters 声明）；
本域管**协议 v1 长驻会话型插件**。两者共用物理目录 `external/Plugin/<id>/`，
互不依赖：插件缺失 → 本域返回空列表，不影响其它域（含 legacy 插件）。

生效前提：新增域已在 `backend/api/__init__.py` 的 `MIGRATED_DOMAINS` +
`DOMAIN_URL_PREFIXS` 登记，否则 `/api/source/*` 全 404 且无报警。
"""
