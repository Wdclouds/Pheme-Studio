"""Pheme-Studio 后端入口。

路由一览（与 SPEC 3.1-3.3 一致）：

- ``GET  /api/health``               健康检查
- ``GET  /api/meta``                 词库与 Demo 能力自述（前端设置页用）
- ``POST /api/studio/run``           4-Agent 协作，SSE 流式返回
- ``POST /api/studio/export``        成品导出，返回 ``{filename, mime_type, content}``
- ``GET  /api/assets/{filename}``    配音 / 配图产物

Tauri 兼容要点：所有返回都是 JSON 或文本，导出不依赖 ``Content-Disposition``
与 ``<a download>``；前端自行构造 Blob 落盘，WebView 与浏览器行为一致。
"""

from __future__ import annotations

import html as html_lib
import json
import logging
import re
import uuid

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from markdown_it import MarkdownIt

from config import APP_NAME, APP_VERSION, get_settings
from orchestrator import Orchestrator, RevisionSession
from schemas import (
    ExportRequest,
    ExportResponse,
    IdeateRequest,
    IdeateResponse,
    LexiconCreateRequest,
    LexiconPatchRequest,
    LexiconResponse,
    ProbeModelsRequest,
    ProbeModelsResponse,
    ProbeSearchRequest,
    ProbeSearchResponse,
    RevisionRequest,
    StudioRequest,
    TTSRequest,
    TTSResponse,
    UploadResponse,
    VoiceOption,
)
from tools import compliance_rules
from tools.compliance_rules import lexicon_summary
from tools.ideation import run_ideate
from tools.llm_client import LLMNotConfigured
from tools.probe import probe_models, probe_search
from tools.tts import VOICES, VOICE, format_duration, resolve_voice, synthesize_speech
from tools.uploads import MAX_UPLOAD_BYTES, UploadError, save_document

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s | %(message)s")
logger = logging.getLogger("pheme.main")

settings = get_settings()
settings.ensure_dirs()

app = FastAPI(
    title=f"{APP_NAME} API",
    version=APP_VERSION,
    description="Agent-Native 一人融媒体工作室：4-Agent 协同 + 红蓝对抗审校 + 视听成品。",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    # SSE 不需要暴露额外响应头；保留以便将来加 X-Session-Id
    expose_headers=["X-Session-Id"],
)

# 产物目录由下面的 GET /api/assets/{filename} 提供：不用 StaticFiles 挂载，
# 是因为后者把路径片段原样拼进文件系统，这里想显式拒绝 `..` 与子目录。


# ---------------------------------------------------------------------------
# 健康与元信息
# ---------------------------------------------------------------------------


@app.get("/api/health")
async def health() -> dict:
    """健康检查。不暴露任何凭据，只说明「能不能走真实模型」。"""
    summary = lexicon_summary()
    return {
        "status": "ok",
        "version": APP_VERSION,
        "env_llm_configured": settings.has_env_credentials,
        "lexicon_size": summary["total"],
        "lexicon_enabled": summary["enabled"],
        "lexicon_custom": summary["custom"],
    }


@app.get("/api/meta")
async def meta() -> dict:
    """前端设置页与「关于」面板需要的静态能力描述。"""
    return {
        "app": APP_NAME,
        "version": APP_VERSION,
        "tts_voices": list(VOICES),
        "tts_voice": VOICE,
        "image_scopes": ["cover_only", "all_scenes"],
        "lexicon": lexicon_summary(),
        "limits": {"max_review_rounds": {"min": 1, "max": 5}, "topic_max_length": 200},
        "events": [
            "session_start",
            "agent_status",
            "tool_call",
            "agent_message",
            "draft_update",
            "audit_report",
            "revision_trigger",
            "asset_ready",
            "human_gate",
            "error",
            "done",
        ],
    }


# ---------------------------------------------------------------------------
# 创作流（SSE）
# ---------------------------------------------------------------------------


@app.post("/api/studio/run")
async def studio_run(request: StudioRequest) -> StreamingResponse:
    """启动一场 4-Agent 创作会话，以 SSE 流式返回。

    返回头里带 ``X-Session-Id``，方便前端在事件流之外也能拿到会话号。
    关闭代理缓冲：``X-Accel-Buffering: no``，避免 nginx 类反代把流攒成一次性返回。
    """
    orchestrator = Orchestrator(request)
    headers = {
        "Cache-Control": "no-cache, no-transform",
        "Connection": "keep-alive",
        "X-Accel-Buffering": "no",
        "X-Session-Id": orchestrator.session_id,
    }
    logger.info("session %s start | topic=%s", orchestrator.session_id, request.topic[:40])
    return StreamingResponse(
        orchestrator.stream(),
        media_type="text/event-stream",
        headers=headers,
    )


@app.post("/api/studio/revise")
async def studio_revise(request: RevisionRequest) -> StreamingResponse:
    """人类总编带着批注把稿子打回主笔，全程 SSE 流式返回。

    流程：``revision_trigger(from_agent=opc)`` → 定向重写 → 复审 → 视听 →
    ``human_gate`` → ``done``。与全自动流程共用同一套事件，前端不用写第二套解析。
    """
    session = RevisionSession(request)
    headers = {
        "Cache-Control": "no-cache, no-transform",
        "Connection": "keep-alive",
        "X-Accel-Buffering": "no",
        "X-Session-Id": session.session_id,
    }
    logger.info(
        "session %s revise | round=%d feedback=%s",
        session.session_id,
        request.current_round + 1,
        request.editor_feedback[:40],
    )
    return StreamingResponse(
        session.stream(),
        media_type="text/event-stream",
        headers=headers,
    )


# ---------------------------------------------------------------------------
# 可配置合规词库（热更新）
# ---------------------------------------------------------------------------
#
# 基线词库（data/compliance_lexicon.json）是只读锚点；用户改动写到
# outputs/custom_lexicon.json。scan_text 每次读合并结果，所以这里的写操作
# 立即影响下一次审校，不需要重启后端。


@app.get("/api/lexicon", response_model=LexiconResponse)
async def get_lexicon() -> LexiconResponse:
    """全部规则（含被禁用的）与统计。"""
    data = compliance_rules.list_rules()
    return LexiconResponse(**data)


@app.post("/api/lexicon", response_model=LexiconResponse, status_code=201)
async def create_lexicon_rule(request: LexiconCreateRequest) -> LexiconResponse:
    """新增一条自定义词条，立即生效。"""
    compliance_rules.create_rule(
        category=request.category,
        severity=request.severity,
        terms=request.terms,
        reason=request.reason,
        suggestion=request.suggestion,
    )
    return LexiconResponse(**compliance_rules.list_rules())


@app.patch("/api/lexicon/{rule_id}", response_model=LexiconResponse)
async def patch_lexicon_rule(rule_id: str, request: LexiconPatchRequest) -> LexiconResponse:
    """开关启用状态；自定义词条还允许改内容（内置词条只能开关）。"""
    patch = request.model_dump(exclude_none=True)
    if not patch:
        raise HTTPException(status_code=400, detail="没有要修改的字段")
    try:
        compliance_rules.patch_rule(rule_id, patch)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"规则不存在：{rule_id}") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return LexiconResponse(**compliance_rules.list_rules())


@app.delete("/api/lexicon/{rule_id}", response_model=LexiconResponse)
async def delete_lexicon_rule(rule_id: str) -> LexiconResponse:
    """删除自定义词条。内置词条不可删（只能禁用）。"""
    try:
        compliance_rules.delete_rule(rule_id)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"规则不存在：{rule_id}") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return LexiconResponse(**compliance_rules.list_rules())


@app.post("/api/lexicon/reset", response_model=LexiconResponse)
async def reset_lexicon_endpoint() -> LexiconResponse:
    """清空全部自定义修改，恢复默认基线。"""
    return LexiconResponse(**compliance_rules.reset_lexicon())


# ---------------------------------------------------------------------------
# 配音：音色列表与独立重合成
# ---------------------------------------------------------------------------


@app.get("/api/tts/voices", response_model=list[VoiceOption])
async def list_tts_voices() -> list[VoiceOption]:
    """可选中文播音音色。"""
    return [VoiceOption(**v) for v in VOICES]


@app.post("/api/studio/tts", response_model=TTSResponse)
async def studio_tts(request: TTSRequest) -> TTSResponse:
    """改词或换音色后重新合成一段 MP3。

    ``provider`` 会如实反映结果：``edge-tts:<voice>`` 是真实合成的；
    ``placeholder`` 表示合成失败退到了静音，前端据此提示。
    """
    voice_id = resolve_voice(request.voice)
    basename = f"{request.session_id or 'tts'}-{uuid.uuid4().hex[:8]}"
    settings.ensure_dirs()
    result = await synthesize_speech(request.text, settings.assets_dir, basename, voice=voice_id)
    return TTSResponse(
        audio_url=result.url,
        duration_seconds=result.duration_seconds,
        duration_hint=format_duration(result.duration_seconds),
        voice=voice_id,
        provider=result.provider,
        note=result.note,
    )


# ---------------------------------------------------------------------------
# 文档上传与选题会（Phase 7）
# ---------------------------------------------------------------------------


@app.post("/api/studio/upload", response_model=UploadResponse)
async def studio_upload(file: UploadFile = File(...)) -> UploadResponse:
    """上传参考文档并抽取纯文本。

    只回元信息与 200 字预览：全文留在 ``outputs/uploads/{doc_id}.json``，
    后面的选题会与 4-Agent 都按 ``doc_id`` 取用，不重复搬运大段文本。
    """
    raw = await file.read()
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=400,
            detail=f"文件超过 {MAX_UPLOAD_BYTES // (1024 * 1024)}MB 上限（{len(raw) // 1024}KB）。",
        )
    try:
        saved = save_document(file.filename or "未命名文档", raw)
    except UploadError as exc:
        # 格式不支持、扫描件无文字层、文件损坏都归到这里，前端直接显示 detail
        raise HTTPException(status_code=400, detail=str(exc)) from None
    logger.info("上传文档 %s（%s，%d 字）", saved["doc_id"], saved["filename"], saved["char_count"])
    return UploadResponse(**saved)


@app.post("/api/studio/ideate", response_model=IdeateResponse)
async def studio_ideate(request: IdeateRequest) -> IdeateResponse:
    """选题会的一轮对话：场景识别 + 附件读取 + 按需联网 + 拟定方案。

    没有 Key 时返回 400 而不是 SSE 错误事件：这是一次普通请求，前端据
    ``code=llm_not_configured`` 弹设置窗，并在关闭后保留已输入内容和附件。
    """
    try:
        return await run_ideate(request, settings)
    except LLMNotConfigured as exc:
        raise HTTPException(
            status_code=400,
            detail={"code": "llm_not_configured", "detail": str(exc)},
        ) from None
    except Exception as exc:  # noqa: BLE001 - 模型/网络错误要给前端可读原因
        logger.warning("选题会失败：%s", exc)
        raise HTTPException(status_code=502, detail=f"选题会失败：{exc}") from None


@app.post("/api/studio/probe-models", response_model=ProbeModelsResponse)
async def studio_probe_models(request: ProbeModelsRequest) -> ProbeModelsResponse:
    """验证上游连通性并返回可用模型名，供设置弹窗一键回填。

    刻意**总是返回 200**：``ok=false`` 表示「配置/网络有问题」，
    和「后端自己出错」是两回事。前端据 ``ok`` 渲染绿色或红色状态条。
    Key 只用于这一次上游请求，不写日志、不落盘、不回显。
    """
    result = await probe_models(request.base_url, request.api_key, request.kind)
    return ProbeModelsResponse(**result)


@app.post("/api/studio/probe-search", response_model=ProbeSearchResponse)
async def studio_probe_search(request: ProbeSearchRequest) -> ProbeSearchResponse:
    """跑一次真实检索，给设置里的「测试信息源」用。

    与 probe-models 一样总是返回 200：``ok=false`` 是「这个配置搜不到东西」，
    不是「后端崩了」。Key 只在本次检索里用于请求上游，不落日志、不回显。
    """
    result = await probe_search(
        search_provider=request.search_provider,
        search_api_key=request.search_api_key,
        search_domains=request.search_domains,
        llm_base_url=request.llm_base_url,
        llm_api_key=request.llm_api_key,
        query=request.query,
    )
    return ProbeSearchResponse(**result)


# ---------------------------------------------------------------------------
# 导出
# ---------------------------------------------------------------------------

@app.post("/api/studio/export", response_model=ExportResponse)
async def studio_export(request: ExportRequest) -> ExportResponse:
    """把成品打包成 Markdown / HTML / JSON。

    返回内容本体而不是文件流：Tauri WebView 与浏览器的下载行为不一致，
    前端统一用 ``new Blob([content])`` 落盘最稳。
    """
    safe_title = _slugify(request.title)
    if request.format == "markdown":
        content = _render_markdown(request)
        filename, mime = f"{safe_title}.md", "text/markdown; charset=utf-8"
    elif request.format == "html":
        content = _render_html(request)
        filename, mime = f"{safe_title}.html", "text/html; charset=utf-8"
    else:
        content = _render_json(request)
        filename, mime = f"{safe_title}.json", "application/json; charset=utf-8"

    return ExportResponse(
        filename=filename,
        mime_type=mime,
        content=content,
        byte_size=len(content.encode("utf-8")),
    )


def _slugify(title: str) -> str:
    """文件名安全化：保留中文与字母数字，其他字符换下划线。"""
    cleaned = re.sub(r"[^\w\u4e00-\u9fff\-]+", "_", title.strip())
    return (cleaned.strip("_") or "pheme_draft")[:60]


def _render_markdown(req: ExportRequest) -> str:
    """Markdown 成品：正文 + 分镜表 + 合规报告。"""
    parts = [f"# {req.title}", ""]
    if req.session_id:
        parts += [f"> 会话 ID：`{req.session_id}`", ""]

    parts += [req.article_markdown.strip(), "", "---", "", "## 短视频分镜", ""]
    if req.video_script:
        parts += ["| 镜头 | 画面 | 口播 | 时长 |", "| --- | --- | --- | --- |"]
        for scene in req.video_script:
            parts.append(
                f"| {scene.scene} | {scene.visual} | {scene.narration} | {scene.duration} |"
            )
    else:
        parts.append("（无分镜）")

    if req.audit_report:
        r = req.audit_report
        parts += [
            "",
            "---",
            "",
            "## 合规审查报告",
            "",
            f"- 轮次：第 {r.round} 轮",
            f"- 结论：{'通过' if r.passed else '不通过'}",
            f"- 总分：{r.score}",
            f"- 规则分：{r.rule_score if r.rule_score is not None else '—'}",
            f"- 模型分：{r.llm_score if r.llm_score is not None else '—'}",
            "",
            r.summary,
            "",
        ]
        if r.issues:
            parts += ["| 严重度 | 类别 | 原文 | 问题 | 建议 |", "| --- | --- | --- | --- | --- |"]
            for issue in r.issues:
                parts.append(
                    f"| {issue.severity} | {issue.category} | {issue.quote} | {issue.reason} | {issue.suggestion} |"
                )

    if req.assets:
        parts += ["", "---", "", "## 视听产物", "", f"- 封面：{req.assets.cover_image_url}",
                  f"- 配音：{req.assets.audio_url}"]
        for img in req.assets.storyboard_images:
            parts.append(f"- 分镜 {img.scene}：{img.image_url}")

    parts += ["", "---", "", f"由 Pheme-Studio（菲墨工坊）v{APP_VERSION} 生成，须经人类总编签发后发布。"]
    return "\n".join(parts)


def _render_html(req: ExportRequest) -> str:
    """HTML 成品：可直接发给编辑或打印，不依赖外部 CSS。"""
    esc = html_lib.escape
    scene_rows = "".join(
        f"<tr><td>{s.scene}</td><td>{esc(s.visual)}</td><td>{esc(s.narration)}</td><td>{esc(s.duration)}</td></tr>"
        for s in req.video_script
    ) or "<tr><td colspan='4'>（无分镜）</td></tr>"

    audit_html = ""
    if req.audit_report:
        r = req.audit_report
        rows = "".join(
            f"<tr class='sev-{i.severity}'><td>{i.severity}</td><td>{esc(i.category)}</td>"
            f"<td><code>{esc(i.quote)}</code></td><td>{esc(i.reason)}</td><td>{esc(i.suggestion)}</td></tr>"
            for i in r.issues
        )
        audit_html = f"""
        <section>
          <h2>合规审查报告</h2>
          <p class="verdict {'pass' if r.passed else 'fail'}">
            第 {r.round} 轮 · {'通过' if r.passed else '不通过'} · {r.score} 分
            （规则 {r.rule_score if r.rule_score is not None else '—'} / 模型 {r.llm_score if r.llm_score is not None else '—'}）
          </p>
          <p>{esc(r.summary)}</p>
          <table><thead><tr><th>严重度</th><th>类别</th><th>原文</th><th>问题</th><th>建议</th></tr></thead>
          <tbody>{rows}</tbody></table>
        </section>"""

    # 正文是 markdown：先转义，再做最小化的标题/段落处理，避免引入 md 依赖
    body = _render_article_html(req.article_markdown)

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(req.title)}</title>
<style>
  :root {{ --ink:#14181f; --muted:#6b7280; --line:#e5e7eb; --accent:#c8392b; --paper:#fdfcfa; }}
  * {{ box-sizing: border-box; }}
  body {{ margin:0; background:var(--paper); color:var(--ink);
         font-family:"Noto Serif SC","Songti SC",Georgia,"Microsoft YaHei",serif; line-height:1.9; }}
  main {{ max-width: 760px; margin: 0 auto; padding: 64px 28px 96px; }}
  h1 {{ font-size: 34px; line-height:1.35; margin: 0 0 8px; letter-spacing:-.5px; }}
  .meta {{ color:var(--muted); font-size:13px; border-bottom:1px solid var(--line); padding-bottom:20px; margin-bottom:36px; }}
  h2 {{ font-size:20px; margin:40px 0 12px; padding-left:12px; border-left:3px solid var(--accent); }}
  p {{ margin: 0 0 18px; }}
  table {{ width:100%; border-collapse:collapse; font-size:14px; margin:16px 0 28px; }}
  th, td {{ border:1px solid var(--line); padding:8px 10px; text-align:left; vertical-align:top; }}
  th {{ background:#f3f4f6; font-family:system-ui,sans-serif; font-size:13px; }}
  code {{ background:#f3f4f6; padding:1px 5px; border-radius:3px; font-size:13px; }}
  .verdict {{ font-family:system-ui,sans-serif; font-weight:600; }}
  .verdict.pass {{ color:#137a4b; }} .verdict.fail {{ color:var(--accent); }}
  tr.sev-high td:first-child {{ color:var(--accent); font-weight:700; }}
  tr.sev-medium td:first-child {{ color:#a16207; font-weight:600; }}
  footer {{ margin-top:56px; padding-top:20px; border-top:1px solid var(--line); color:var(--muted); font-size:13px; }}
</style>
</head>
<body>
<main>
  <article>
    <h1>{esc(req.title)}</h1>
    <div class="meta">Pheme-Studio（菲墨工坊）· 会话 {esc(req.session_id or 'demo')} · 待人类总编签发</div>
    {body}
  </article>
  <section>
    <h2>短视频分镜</h2>
    <table><thead><tr><th>镜头</th><th>画面</th><th>口播</th><th>时长</th></tr></thead><tbody>{scene_rows}</tbody></table>
  </section>
  {audit_html}
  <footer>由 Pheme-Studio v{APP_VERSION} 生成 · 审校仅作辅助提示，最终责任在签发人。</footer>
</main>
</body>
</html>
"""


def _render_article_html(markdown: str) -> str:
    """把正文 Markdown 渲染成 HTML。

    用 ``markdown-it-py``（CommonMark 0.31.2）而不是手写转换：导出稿会有人
    在正文里放列表、引用、加粗，手写版本只能处理标题和段落，其余全被当成
    纯文本。``html=False`` 是关键——它把原生 HTML 转义掉，否则模型生成一段
    ``<script>`` 就会直接进导出文件。
    """
    md = MarkdownIt("commonmark", {"html": False, "linkify": False})
    return md.render(markdown)


def _render_json(req: ExportRequest) -> str:
    """JSON 成品：给下游系统（CMS、审核台账）消费。"""
    return json.dumps(
        {
            "generator": f"{APP_NAME} v{APP_VERSION}",
            "session_id": req.session_id,
            "title": req.title,
            "article_markdown": req.article_markdown,
            "video_script": [s.model_dump() for s in req.video_script],
            "audit_report": req.audit_report.model_dump() if req.audit_report else None,
            "assets": req.assets.model_dump() if req.assets else None,
            "requires_human_signoff": True,
        },
        ensure_ascii=False,
        indent=2,
    )


# ---------------------------------------------------------------------------
# 静态产物（额外加一层存在性检查，给出比 404 更清楚的错误）
# ---------------------------------------------------------------------------


@app.get("/api/assets/{filename}")
async def get_asset(filename: str) -> FileResponse:
    """返回配音 / 配图。路径做白名单校验，拒绝子目录与 ``..``。"""
    if "/" in filename or "\\" in filename or filename.startswith("."):
        raise HTTPException(status_code=400, detail="非法文件名")
    path = settings.assets_dir / filename
    if not path.is_file():
        raise HTTPException(status_code=404, detail=f"产物不存在：{filename}")
    return FileResponse(path)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "main:app",
        host=settings.host,
        port=settings.port,
        reload=True,
        log_level="info",
    )
