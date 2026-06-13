#!/usr/bin/env python3
"""
ADB UI 自动化 Agent
功能：抓取手机页面XML元素 + 截图，根据自然语言指令点击热区跳转页面
设备管理能力：WiFi连接、设备切换、断开连接（均通过API暴露给Web端）
"""

import subprocess
import json
import os
import sys
import re
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Optional

# ─────────────────────────────────────────
# UI 探索树（录制模式）
# ─────────────────────────────────────────

class TreeNode:
    """探索树中的一个节点，对应一次截图状态"""
    def __init__(self, node_id: str, name: str, parent_id: str | None,
                 screenshot_rel: str, elements: list, depth: int):
        self.id = node_id
        self.name = name
        self.parent_id = parent_id
        self.screenshot_rel = screenshot_rel  # 相对 adb_workspace 的路径
        self.elements = elements
        self.click_action = None  # dict: {index, text, x, y, bounds, element}
        self.children_ids: list[str] = []
        self.timestamp = time.strftime("%H:%M:%S")
        self.depth = depth
        self.notes = ""

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "parent_id": self.parent_id,
            "screenshot_rel": self.screenshot_rel,
            "elements_count": len(self.elements),
            "click_action": self.click_action,
            "children": self.children_ids,
            "timestamp": self.timestamp,
            "depth": self.depth,
            "notes": self.notes,
        }


class TreeManager:
    """管理 UI 探索树，支持录制/回溯/导出"""
    def __init__(self, work_dir: str):
        self.work_dir = work_dir
        self.nodes: dict[str, TreeNode] = {}
        self.root_id: str | None = None
        self._counter = 0

    def _next_id(self) -> str:
        self._counter += 1
        return f"node_{self._counter:04d}"

    def add_root(self, screenshot_rel: str, elements: list) -> str:
        """添加根节点（初始页面），如果已存在则更新"""
        if self.root_id and self.root_id in self.nodes:
            # 更新现有根节点
            root = self.nodes[self.root_id]
            root.screenshot_rel = screenshot_rel
            root.elements = elements
            return self.root_id
        nid = self._next_id()
        node = TreeNode(nid, "🏠 首页", None, screenshot_rel, elements, 0)
        self.nodes[nid] = node
        self.root_id = nid
        return nid

    def add_child(self, parent_id: str, screenshot_rel: str,
                  elements: list, click_action: dict) -> str:
        """添加子节点（点击后进入的页面），返回新节点ID"""
        if parent_id not in self.nodes:
            raise ValueError(f"父节点 {parent_id} 不存在")
        parent = self.nodes[parent_id]
        nid = self._next_id()
        # 默认名称：用点击的文字
        default_name = f"📄 {click_action.get('text', click_action.get('index', '?'))}"
        node = TreeNode(nid, default_name, parent_id,
                        screenshot_rel, elements, parent.depth + 1)
        node.click_action = click_action
        self.nodes[nid] = node
        parent.children_ids.append(nid)
        return nid

    def rename_node(self, node_id: str, name: str) -> bool:
        if node_id not in self.nodes:
            return False
        self.nodes[node_id].name = name
        return True

    def set_notes(self, node_id: str, notes: str) -> bool:
        if node_id not in self.nodes:
            return False
        self.nodes[node_id].notes = notes
        return True

    def delete_node(self, node_id: str) -> bool:
        """删除节点及其所有子节点"""
        if node_id not in self.nodes:
            return False
        # 递归删除子节点
        def _delete(nid):
            node = self.nodes.get(nid)
            if not node:
                return
            for cid in node.children_ids:
                _delete(cid)
            del self.nodes[nid]
        _delete(node_id)
        if node_id == self.root_id:
            self.root_id = None
        return True

    def _get_path(self, nid: str) -> list:
        """获取从根到指定节点的完整路径（面包屑），每步含点击信息"""
        path = []
        cur = nid
        while cur:
            node = self.nodes.get(cur)
            if not node:
                break
            step = {
                "node_id": node.id,
                "name": node.name,
                "depth": node.depth,
                "screenshot_rel": node.screenshot_rel,
            }
            if node.click_action:
                ca = node.click_action
                step["click"] = {
                    "text": ca.get("text", ""),
                    "x": ca.get("x", 0),
                    "y": ca.get("y", 0),
                    "class": ca.get("class", ""),
                }
            path.insert(0, step)
            cur = node.parent_id
        return path

    def get_tree(self) -> dict:
        """返回整棵树的 JSON 可序列化结构（含路径信息）"""
        nodes_list = []
        for nid, node in self.nodes.items():
            d = node.to_dict()
            d["elements"] = node.elements  # 完整元素列表
            d["path"] = self._get_path(nid)  # 从根到当前节点的完整路径
            # 上一层 / 下一层 关系
            if node.parent_id:
                parent = self.nodes.get(node.parent_id)
                d["parent_name"] = parent.name if parent else node.parent_id
            if node.children_ids:
                d["children_names"] = []
                for cid in node.children_ids:
                    cn = self.nodes.get(cid)
                    if cn:
                        d["children_names"].append({"id": cid, "name": cn.name})
            nodes_list.append(d)
        return {"root_id": self.root_id, "nodes": nodes_list}

    def get_node(self, node_id: str) -> TreeNode | None:
        return self.nodes.get(node_id)

    def clear(self):
        self.nodes.clear()
        self.root_id = None
        self._counter = 0

    def export_markdown(self) -> str:
        """导出为 Markdown 格式的完整浏览报告（含元素列表和截图引用）"""
        if not self.root_id:
            return "# UI 探索树\n\n（无数据）\n"
        lines = [
            "# UI 探索树 完整报告\n\n",
            f"**生成时间**: {time.strftime('%Y-%m-%d %H:%M:%S')}\n",
            f"**节点总数**: {len(self.nodes)}\n\n",
            "---\n\n",
        ]

        # ── 流程总览 ──
        lines.append("## 📊 流程总览\n\n")
        lines.append("从首页出发，点击不同热区进入子页面，形成以下操作路径：\n\n")
        lines.append("```\n")
        def _overview(nid, indent):
            node = self.nodes.get(nid)
            if not node:
                return
            prefix = "  " * indent
            if indent > 0 and node.click_action:
                ca = node.click_action
                lines.append(f"{prefix}│  └─ 点击 [{ca.get('text','?')}] @({ca.get('x')},{ca.get('y')}) → **{node.name}**\n")
            else:
                lines.append(f"{prefix}🏠 **{node.name}** (根节点)\n")
            for cid in node.children_ids:
                _overview(cid, indent + 1)
        _overview(self.root_id, 0)
        lines.append("```\n\n---\n\n")

        def _walk(nid, indent_level):
            node = self.nodes.get(nid)
            if not node:
                return
            heading = "#" * min(indent_level + 2, 6)
            lines.append(f"{heading} {node.name}\n\n")

            # ── 面包屑导航（上一层 → 当前 → 下一层） ──
            path = self._get_path(nid)
            if len(path) > 1:
                lines.append("### 🧭 导航路径\n\n")
                bread_parts = []
                for p in path[:-1]:
                    bread_parts.append(f"[{p['name']}]")
                bread_parts.append(f"**📍 {node.name} (当前)**")
                lines.append(" → ".join(bread_parts) + "\n\n")
            elif node.depth == 0:
                lines.append("### 🧭 导航路径\n\n")
                lines.append(f"📍 **{node.name}** — 这是探索的起点\n\n")

            # 基本信息
            lines.append(f"- **节点ID**: `{node.id}`\n")
            lines.append(f"- **深度**: 第 {node.depth} 层\n")
            lines.append(f"- **时间**: {node.timestamp}\n")

            # 上一层关系
            if node.parent_id:
                parent = self.nodes.get(node.parent_id)
                parent_name = parent.name if parent else node.parent_id
                lines.append(f"- **⬆️ 上一层（父节点）**: `{node.parent_id}` → **{parent_name}**\n")
            else:
                lines.append(f"- **⬆️ 上一层（父节点）**: 无（根节点）\n")

            # 下一层关系
            if node.children_ids:
                lines.append(f"- **⬇️ 下一层（子节点）**:\n")
                for cid in node.children_ids:
                    cn = self.nodes.get(cid)
                    if cn:
                        ca_str = ""
                        if cn.click_action:
                            ca_str = f" — 通过点击 `[{cn.click_action.get('text','?')}]` 进入"
                        lines.append(f"  - `{cid}` → **{cn.name}**{ca_str}\n")
            else:
                lines.append(f"- **⬇️ 下一层（子节点）**: 无（叶子节点）\n")

            # 点击动作（本节点是如何被进入的）
            if node.click_action:
                ca = node.click_action
                lines.append(f"\n### 🖱️ 进入方式（上层点击了什么来到这里）\n\n")
                lines.append(f"| 属性 | 值 |\n")
                lines.append(f"|------|----|\n")
                lines.append(f"| 点击坐标 | ({ca.get('x')}, {ca.get('y')}) |\n")
                lines.append(f"| 点击文字 | `{ca.get('text', 'N/A')}` |\n")
                lines.append(f"| 元素类型 | `{ca.get('class', 'N/A')}` |\n")
                lines.append(f"| 元素边界 | {ca.get('bounds', [])} |\n")

            # 截图
            if node.screenshot_rel:
                lines.append(f"\n### 📸 截图\n\n")
                lines.append(f"![{node.name}](screenshots/{os.path.basename(node.screenshot_rel)})\n\n")

            # 可点击元素列表（从本层可以跳到哪里）
            if node.elements:
                lines.append(f"\n### 🎯 本页可点击元素（从此页可跳转到下一层） ({len(node.elements)} 个)\n\n")
                lines.append("| # | 文字 | 类型 | 坐标 | 可点击 |\n")
                lines.append("|---|------|------|------|--------|\n")
                for i, el in enumerate(node.elements):
                    text = el.get('text', '') or el.get('content_desc', '') or '(无文字)'
                    cls = el.get('class', '').split('.')[-1] if el.get('class') else ''
                    center = el.get('center', [0, 0])
                    enabled = '✅' if el.get('enabled') else '❌'
                    # 标记该元素是否已被探索
                    explored = ''
                    for cid in node.children_ids:
                        cn = self.nodes.get(cid)
                        if cn and cn.click_action and cn.click_action.get('text') == text:
                            explored = ' 🔍已探索'
                            break
                    lines.append(f"| {i} | {text} | {cls} | ({center[0]},{center[1]}) | {enabled}{explored} |\n")

            # 备注
            if node.notes:
                lines.append(f"\n> 📝 {node.notes}\n")

            lines.append("\n---\n\n")

            for cid in node.children_ids:
                _walk(cid, indent_level + 1)

        _walk(self.root_id, 0)
        return "".join(lines)

    def export_full_zip(self, output_path: str = None) -> str:
        """导出完整 ZIP 包：report.html + report.md + data.json + screenshots/
        返回 ZIP 文件路径
        """
        import tempfile, shutil

        if output_path is None:
            output_path = os.path.join(self.work_dir, "explore_report.zip")

        # 创建临时目录
        tmpdir = tempfile.mkdtemp(prefix="adb_export_")
        screenshots_dir = os.path.join(tmpdir, "screenshots")
        os.makedirs(screenshots_dir, exist_ok=True)

        # 1. 写入 data.json（完整结构化数据）
        json_path = os.path.join(tmpdir, "data.json")
        tree_data = self.get_tree()
        # 为每个节点添加完整的元素列表到 JSON
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(tree_data, f, ensure_ascii=False, indent=2)

        # 2. 写入 report.md（Markdown 流程说明）
        md_path = os.path.join(tmpdir, "report.md")
        md_content = self.export_markdown()
        with open(md_path, "w", encoding="utf-8") as f:
            f.write(md_content)

        # 3. 复制所有截图到 screenshots/
        for nid, node in self.nodes.items():
            if node.screenshot_rel:
                src = os.path.join(self.work_dir, node.screenshot_rel)
                if os.path.exists(src):
                    dst = os.path.join(screenshots_dir, os.path.basename(node.screenshot_rel))
                    shutil.copy2(src, dst)

        # 4. 生成 report.html（可视化，内嵌 base64 截图）
        html_path = os.path.join(tmpdir, "report.html")
        html_content = self._build_report_html()
        with open(html_path, "w", encoding="utf-8") as f:
            f.write(html_content)

        # 5. 打包 ZIP
        import zipfile
        with zipfile.ZipFile(output_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for root, dirs, files in os.walk(tmpdir):
                for fn in files:
                    abs_path = os.path.join(root, fn)
                    rel_path = os.path.relpath(abs_path, tmpdir)
                    zf.write(abs_path, rel_path)

        # 清理临时目录
        shutil.rmtree(tmpdir, ignore_errors=True)

        return output_path

    def _build_report_html(self) -> str:
        """生成自包含 HTML 报告（内嵌 base64 截图）"""
        import base64

        def _img_b64(filepath):
            if not filepath or not os.path.exists(filepath):
                return ""
            with open(filepath, "rb") as f:
                return base64.b64encode(f.read()).decode("utf-8")

        nodes_json = json.dumps(self.get_tree(), ensure_ascii=False)

        # 构建每张截图的内联数据
        screenshots_js = {}
        for nid, node in self.nodes.items():
            if node.screenshot_rel:
                fpath = os.path.join(self.work_dir, node.screenshot_rel)
                b64 = _img_b64(fpath)
                if b64:
                    screenshots_js[nid] = b64
        screenshots_json = json.dumps(screenshots_js, ensure_ascii=False)

        html = f'''<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>UI 探索树 完整报告</title>
<style>
*{{margin:0;padding:0;box-sizing:border-box}}
body{{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;display:flex;height:100vh;background:#1a1a2e;color:#eee}}
#sidebar{{width:300px;background:#16213e;overflow-y:auto;padding:16px;border-right:1px solid #0f3460;flex-shrink:0}}
#sidebar h2{{font-size:16px;margin-bottom:12px;color:#e94560}}
#sidebar h3{{font-size:13px;color:#aaa;margin:8px 0 4px}}
.tree-node{{cursor:pointer;padding:6px 8px;margin:2px 0;border-radius:6px;font-size:13px;transition:all .2s;border-left:3px solid transparent;display:flex;align-items:center;gap:6px}}
.tree-node:hover{{background:#1a1a3e}}
.tree-node.active{{background:#0f3460;border-left-color:#e94560}}
.tree-node .depth-line{{color:#555;white-space:pre}}
.tree-node .icon{{font-size:14px}}
.tree-node .name{{flex:1}}
.tree-node .ts{{font-size:10px;color:#666}}
#main{{flex:1;overflow-y:auto;padding:24px}}
.panel{{display:none}}
.panel.active{{display:block}}
.node-header{{margin-bottom:20px}}
.node-header h1{{font-size:24px;color:#e94560;margin-bottom:8px}}
.node-header .meta{{display:flex;gap:20px;flex-wrap:wrap;font-size:13px;color:#999;margin-bottom:12px}}
.node-header .meta span{{background:#16213e;padding:4px 10px;border-radius:4px}}
.screenshot-box{{margin-bottom:24px;border-radius:12px;overflow:hidden;border:2px solid #0f3460;background:#000}}
.screenshot-box img{{width:100%;display:block;max-width:400px}}
.info-grid{{display:grid;grid-template-columns:1fr 1fr;gap:16px;margin-bottom:24px}}
.info-card{{background:#16213e;border-radius:10px;padding:16px}}
.info-card h3{{font-size:14px;color:#e94560;margin-bottom:8px}}
.info-card p,.info-card li{{font-size:13px;color:#ccc;line-height:1.6}}
.info-card ul{{list-style:none}}
.info-card ul li{{padding:3px 0;border-bottom:1px solid #1a1a3e}}
.info-card ul li:last-child{{border-bottom:none}}
.elem-table{{width:100%;border-collapse:collapse;font-size:12px;margin-top:8px}}
.elem-table th{{text-align:left;padding:8px;background:#0f3460;color:#e94560;font-size:11px}}
.elem-table td{{padding:6px 8px;border-bottom:1px solid #1a1a3e;color:#ccc}}
.elem-table tr:hover td{{background:#1a1a3e}}
.click-badge{{display:inline-block;background:#e94560;color:#fff;padding:2px 8px;border-radius:10px;font-size:11px;margin-right:4px}}
.notes-box{{background:#1a1a3e;border-left:3px solid #e94560;padding:12px 16px;border-radius:6px;margin:16px 0;font-size:13px;color:#aaa}}
.children-nav{{display:flex;gap:8px;flex-wrap:wrap;margin:16px 0}}
.children-nav button{{background:#0f3460;border:none;color:#ccc;padding:8px 14px;border-radius:8px;cursor:pointer;font-size:13px;transition:all .2s}}
.children-nav button:hover{{background:#e94560;color:#fff}}
.breadcrumb{{display:flex;flex-wrap:wrap;gap:4px;align-items:center;margin-bottom:16px;font-size:13px}}
.breadcrumb a{{color:#e94560;text-decoration:none;cursor:pointer}}
.breadcrumb a:hover{{text-decoration:underline}}
.breadcrumb .sep{{color:#555}}
.breadcrumb .current{{color:#fff;font-weight:bold}}
.rel-nav{{display:flex;gap:12px;margin-bottom:16px}}
.rel-nav a{{background:#0f3460;color:#ccc;padding:6px 14px;border-radius:6px;text-decoration:none;font-size:13px;cursor:pointer;transition:all .2s}}
.rel-nav a:hover{{background:#e94560;color:#fff}}
</style>
</head>
<body>
<div id="sidebar">
  <h2>🌳 UI 探索树</h2>
  <h3>节点列表</h3>
  <div id="treeNav"></div>
  <div style="margin-top:20px;font-size:11px;color:#555">
    生成时间: {time.strftime('%Y-%m-%d %H:%M:%S')}<br>
    节点总数: {len(self.nodes)}
  </div>
</div>
<div id="main"><div class="empty">👈 点击左侧节点查看详情</div></div>

<script>
const TREE = {nodes_json};
const SCREENSHOTS = {screenshots_json};

function buildNav() {{
  const treeNav = document.getElementById('treeNav');
  treeNav.innerHTML = '';
  if (!TREE.root_id) return;

  function renderNode(nid, indent) {{
    const node = TREE.nodes.find(n => n.id === nid);
    if (!node) return;
    const div = document.createElement('div');
    div.className = 'tree-node';
    div.innerHTML = '<span class="depth-line">' + '  '.repeat(indent) + '</span>' +
      (node.children && node.children.length ? '<span class="icon">📂</span>' : '<span class="icon">📄</span>') +
      '<span class="name">' + node.name + '</span>' +
      '<span class="ts">' + node.timestamp + '</span>';
    div.onclick = () => showNode(nid);
    treeNav.appendChild(div);
    if (node.children) {{
      node.children.forEach(cid => renderNode(cid, indent + 1));
    }}
  }}
  renderNode(TREE.root_id, 0);
}}

function showNode(nid) {{
  const node = TREE.nodes.find(n => n.id === nid);
  if (!node) return;

  document.querySelectorAll('.tree-node').forEach(el => el.classList.remove('active'));
  document.querySelectorAll('.tree-node').forEach(el => {{
    if (el.textContent.includes(node.name)) el.classList.add('active');
  }});

  const main = document.getElementById('main');
  const b64 = SCREENSHOTS[nid] || '';

  // 面包屑导航
  let breadcrumbHtml = '';
  if (node.path && node.path.length > 0) {{
    let parts = node.path.map((p, i) => {{
      if (i === node.path.length - 1) {{
        return '<span class="current">📍 ' + p.name + '</span>';
      }}
      return '<a onclick="showNode(\'' + p.node_id + '\')">' + p.name + '</a>' +
        (p.click ? ' <span style="color:#888;font-size:11px">[点' + p.click.text + '@(' + p.click.x + ',' + p.click.y + ')]</span>' : '') +
        ' <span class="sep">→</span> ';
    }}).join('');
    breadcrumbHtml = '<div class="breadcrumb">' + parts + '</div>';
  }}

  // 上/下一层导航
  let relNavHtml = '';
  if (node.parent_id) {{
    const parent = TREE.nodes.find(n => n.id === node.parent_id);
    if (parent) {{
      relNavHtml += '<a onclick="showNode(\'' + node.parent_id + '\')">⬆️ 上一层: ' + parent.name + '</a>';
    }}
  }}
  if (node.children && node.children.length > 0) {{
    node.children.forEach(cid => {{
      const cn = TREE.nodes.find(n => n.id === cid);
      if (cn) {{
        const caText = cn.click_action ? ' [点' + cn.click_action.text + ']' : '';
        relNavHtml += '<a onclick="showNode(\'' + cid + '\')">⬇️ 下一层: ' + cn.name + caText + '</a>';
      }}
    }});
  }}
  if (relNavHtml) {{
    relNavHtml = '<div class="rel-nav">' + relNavHtml + '</div>';
  }}

  let clickHtml = '';
  if (node.click_action) {{
    const ca = node.click_action;
    clickHtml = `<div class="info-card">
      <h3>🖱️ 进入方式（上层点击了什么）</h3>
      <p>坐标: <span class="click-badge">(${{ca.x}}, ${{ca.y}})</span></p>
      <p>文字: <strong>${{ca.text || 'N/A'}}</strong></p>
      <p>类型: <code>${{ca.class || 'N/A'}}</code></p>
      <p>边界: [${{(ca.bounds||[]).join(', ')}}]</p>
    </div>`;
  }}

  let elementsHtml = '';
  if (node.elements && node.elements.length > 0) {{
    let rows = node.elements.map((el, i) => {{
      const text = el.text || el.content_desc || '(无文字)';
      const cls = (el.class || '').split('.').pop();
      const center = el.center || [0,0];
      const enabled = el.enabled ? '✅' : '❌';
      // 检查是否已探索
      let explored = '';
      if (node.children) {{
        for (let ci = 0; ci < node.children.length; ci++) {{
          const cn = TREE.nodes.find(n => n.id === node.children[ci]);
          if (cn && cn.click_action && cn.click_action.text === text) {{
            explored = ' 🔍已探索';
            break;
          }}
        }}
      }}
      return `<tr><td>${{i}}</td><td>${{text}}</td><td>${{cls}}</td><td>(${{center[0]}},${{center[1]}})</td><td>${{enabled}}${{explored}}</td></tr>`;
    }}).join('');
    elementsHtml = `<div class="info-card" style="grid-column:1/-1">
      <h3>🎯 本页可点击元素 (${{node.elements.length}} 个) — 点击可跳到下一层</h3>
      <table class="elem-table">
        <thead><tr><th>#</th><th>文字</th><th>类型</th><th>坐标</th><th>可点击</th></tr></thead>
        <tbody>${{rows}}</tbody>
      </table>
    </div>`;
  }}

  let notesHtml = '';
  if (node.notes) {{
    notesHtml = `<div class="notes-box">📝 ${{node.notes}}</div>`;
  }}

  let childrenHtml = '';
  if (node.children && node.children.length > 0) {{
    let btns = node.children.map(cid => {{
      const cn = TREE.nodes.find(n => n.id === cid);
      const cname = cn ? cn.name : cid;
      return `<button onclick="showNode('${{cid}}')">📄 ${{cname}}</button>`;
    }}).join('');
    childrenHtml = `<div style="margin:20px 0"><h3 style="color:#e94560;margin-bottom:8px">📂 子节点</h3>
      <div class="children-nav">${{btns}}</div></div>`;
  }}

  main.innerHTML = `
    <div class="node-header">
      <h1>${{node.name}}</h1>
      <div class="meta">
        <span>ID: ${{node.id}}</span>
        <span>第 ${{node.depth}} 层</span>
        <span>时间: ${{node.timestamp}}</span>
        <span>可点击元素: ${{node.elements_count}}</span>
      </div>
    </div>
    ${{breadcrumbHtml}}
    ${{relNavHtml}}
    <div class="screenshot-box">
      ${{b64 ? '<img src="data:image/png;base64,' + b64 + '" alt="' + node.name + '">' : '<div style="padding:40px;color:#666;text-align:center">无截图</div>'}}
    </div>
    <div class="info-grid">
      ${{clickHtml}}
      ${{elementsHtml}}
    </div>
    ${{notesHtml}}
    ${{childrenHtml}}
  `;
}}

// 初始化
buildNav();
if (TREE.root_id) {{
  showNode(TREE.root_id);
}}
</script>
</body>
</html>'''
        return html

# ─────────────────────────────────────────
# ADB 基础操作
# ─────────────────────────────────────────

def run_adb(args: list, timeout: int = 15) -> tuple:
    """执行 adb 命令，返回 (returncode, stdout, stderr)"""
    cmd = ["adb"] + args
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout
        )
        return result.returncode, result.stdout, result.stderr
    except subprocess.TimeoutExpired:
        return -1, "", "timeout"
    except FileNotFoundError:
        return -1, "", "adb not found"


def get_devices() -> list:
    """获取已连接设备列表"""
    code, out, _ = run_adb(["devices"])
    devices = []
    for line in out.strip().splitlines()[1:]:
        line = line.strip()
        if line and "\t" in line:
            serial, status = line.split("\t", 1)
            if status.strip() == "device":
                devices.append(serial.strip())
    return devices


def get_screen_size(serial: str = None) -> tuple:
    """获取屏幕分辨率"""
    args = ["-s", serial, "shell", "wm", "size"] if serial else ["shell", "wm", "size"]
    _, out, _ = run_adb(args)
    match = re.search(r"(\d+)x(\d+)", out)
    if match:
        return int(match.group(1)), int(match.group(2))
    return 1080, 1920


def take_screenshot(output_path: str, serial: str = None) -> bool:
    """截图并保存到本地"""
    remote_path = "/sdcard/adb_agent_screenshot.png"
    base_args = ["-s", serial] if serial else []
    code, _, _ = run_adb(base_args + ["shell", "screencap", "-p", remote_path])
    if code != 0:
        return False
    code, _, _ = run_adb(base_args + ["pull", remote_path, output_path])
    return code == 0


def dump_ui_xml(output_path: str, serial: str = None) -> bool:
    """导出当前页面 UI XML"""
    remote_path = "/sdcard/adb_agent_ui.xml"
    base_args = ["-s", serial] if serial else []
    code, _, _ = run_adb(base_args + ["shell", "uiautomator", "dump", remote_path])
    if code != 0:
        return False
    code, _, _ = run_adb(base_args + ["pull", remote_path, output_path])
    return code == 0


def tap(x: int, y: int, serial: str = None) -> bool:
    """点击指定坐标"""
    base_args = ["-s", serial] if serial else []
    code, _, _ = run_adb(base_args + ["shell", "input", "tap", str(x), str(y)])
    return code == 0


def swipe(x1: int, y1: int, x2: int, y2: int, duration_ms: int = 300, serial: str = None) -> bool:
    """滑动"""
    base_args = ["-s", serial] if serial else []
    code, _, _ = run_adb(base_args + ["shell", "input", "swipe",
                                       str(x1), str(y1), str(x2), str(y2), str(duration_ms)])
    return code == 0


def press_back(serial: str = None) -> bool:
    """按返回键"""
    base_args = ["-s", serial] if serial else []
    code, _, _ = run_adb(base_args + ["shell", "input", "keyevent", "KEYCODE_BACK"])
    return code == 0


def press_home(serial: str = None) -> bool:
    """按 Home 键"""
    base_args = ["-s", serial] if serial else []
    code, _, _ = run_adb(base_args + ["shell", "input", "keyevent", "KEYCODE_HOME"])
    return code == 0


def input_text(text: str, serial: str = None) -> bool:
    """输入文字"""
    base_args = ["-s", serial] if serial else []
    escaped = text.replace(" ", "%s").replace("'", "\\'")
    code, _, _ = run_adb(base_args + ["shell", "input", "text", escaped])
    return code == 0


def launch_app(package: str, activity: str = None, serial: str = None) -> bool:
    """启动 APP"""
    base_args = ["-s", serial] if serial else []
    if activity:
        intent = f"{package}/{activity}"
        code, _, _ = run_adb(base_args + ["shell", "am", "start", "-n", intent])
    else:
        code, _, _ = run_adb(base_args + ["shell", "monkey", "-p", package,
                                           "-c", "android.intent.category.LAUNCHER", "1"])
    return code == 0


def get_current_package(serial: str = None) -> str:
    """获取当前前台 APP 包名（用 dumpsys 直接 grep，避免 shell 管道问题）"""
    base_args = ["-s", serial] if serial else []
    code, out, _ = run_adb(base_args + ["shell", "dumpsys", "window", "windows"])
    # 在输出中搜索 mCurrentFocus
    for line in out.splitlines():
        if "mCurrentFocus" in line:
            match = re.search(r"(\S+)/(\S+)", line)
            if match:
                return match.group(1)
    return ""


def adb_connect(ip_port: str) -> bool:
    """WiFi 连接设备"""
    code, out, _ = run_adb(["connect", ip_port])
    return "connected" in out.lower() or "already connected" in out.lower()


def adb_disconnect(ip_port: str = None) -> bool:
    """断开设备连接"""
    if ip_port:
        code, _, _ = run_adb(["disconnect", ip_port])
    else:
        code, _, _ = run_adb(["disconnect"])
    return code == 0


# ─────────────────────────────────────────
# XML 解析 & 元素定位
# ─────────────────────────────────────────

def parse_bounds(bounds_str: str) -> tuple:
    """解析 [x1,y1][x2,y2] 格式的 bounds"""
    nums = re.findall(r"\d+", bounds_str)
    if len(nums) == 4:
        return int(nums[0]), int(nums[1]), int(nums[2]), int(nums[3])
    return 0, 0, 0, 0


def bounds_center(bounds: tuple) -> tuple:
    """返回 bounds 中心坐标"""
    x1, y1, x2, y2 = bounds
    return (x1 + x2) // 2, (y1 + y2) // 2


def element_to_dict(elem: ET.Element) -> dict:
    """将 XML 元素转为字典"""
    attribs = dict(elem.attrib)
    bounds_str = attribs.get("bounds", "[0,0][0,0]")
    bounds = parse_bounds(bounds_str)
    cx, cy = bounds_center(bounds)
    return {
        "class": attribs.get("class", ""),
        "resource_id": attribs.get("resource-id", ""),
        "text": attribs.get("text", ""),
        "content_desc": attribs.get("content-desc", ""),
        "clickable": attribs.get("clickable", "false") == "true",
        "checkable": attribs.get("checkable", "false") == "true",
        "checked": attribs.get("checked", "false") == "true",
        "enabled": attribs.get("enabled", "true") == "true",
        "focusable": attribs.get("focusable", "false") == "true",
        "scrollable": attribs.get("scrollable", "false") == "true",
        "bounds": list(bounds),
        "center": [cx, cy],
        "bounds_str": bounds_str,
        "children": [element_to_dict(child) for child in elem]
    }


def flatten_elements(node: dict, result: list = None, depth: int = 0) -> list:
    """将嵌套元素树展平为列表"""
    if result is None:
        result = []
    node_copy = {k: v for k, v in node.items() if k != "children"}
    node_copy["depth"] = depth
    has_text = bool(node.get("text") or node.get("content_desc"))
    is_interactive = node.get("clickable") or node.get("scrollable")
    if has_text or is_interactive:
        result.append(node_copy)
    for child in node.get("children", []):
        flatten_elements(child, result, depth + 1)
    return result


def parse_xml_file(xml_path: str) -> dict:
    """解析 XML 文件，返回完整元素树和展平列表"""
    try:
        tree = ET.parse(xml_path)
        root = tree.getroot()
        actual_root = root if root.tag != "hierarchy" else (list(root)[0] if list(root) else root)
        element_tree = element_to_dict(actual_root)
        flat_elements = flatten_elements(element_tree)
        clickable_elements = [e for e in flat_elements if e.get("clickable")]
        return {
            "tree": element_tree,
            "flat": flat_elements,
            "clickable": clickable_elements,
            "total_count": len(flat_elements),
            "clickable_count": len(clickable_elements)
        }
    except Exception as e:
        return {"error": str(e), "tree": {}, "flat": [], "clickable": []}


def find_element_by_text(elements: list, query: str, fuzzy: bool = True) -> Optional[dict]:
    """根据文字/描述查找元素"""
    query_lower = query.lower()
    for elem in elements:
        text = (elem.get("text", "") + " " + elem.get("content_desc", "")).strip().lower()
        if text == query_lower:
            return elem
    if fuzzy:
        for elem in elements:
            text = (elem.get("text", "") + " " + elem.get("content_desc", "")).strip().lower()
            if query_lower in text or text in query_lower:
                return elem
    return None


def find_element_by_id(elements: list, resource_id: str) -> Optional[dict]:
    """根据 resource-id 查找元素"""
    for elem in elements:
        if resource_id in elem.get("resource_id", ""):
            return elem
    return None


# ─────────────────────────────────────────
# 页面快照 & 状态管理
# ─────────────────────────────────────────

class PageSnapshot:
    """当前页面状态快照"""
    def __init__(self, work_dir: str, serial: str = None):
        self.work_dir = Path(work_dir)
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.serial = serial
        self.screenshot_path = str(self.work_dir / "screenshot.png")
        self.xml_path = str(self.work_dir / "ui.xml")
        self.elements = {}
        self.timestamp = 0

    def capture(self) -> bool:
        """抓取当前页面（截图 + XML）"""
        print("📸 截图中...")
        ok1 = take_screenshot(self.screenshot_path, self.serial)
        if not ok1:
            print("❌ 截图失败")
            return False
        print("🔍 导出 UI XML...")
        ok2 = dump_ui_xml(self.xml_path, self.serial)
        if ok2:
            print("🧩 解析元素...")
            self.elements = parse_xml_file(self.xml_path)
        self.timestamp = time.time()
        return ok1 and ok2

    def get_summary(self) -> str:
        """获取页面元素摘要"""
        if not self.elements:
            return "未能获取页面信息"
        lines = [f"页面共 {self.elements['total_count']} 个有内容元素，{self.elements['clickable_count']} 个可点击元素\n"]
        lines.append("=== 可点击元素列表 ===")
        for i, elem in enumerate(self.elements.get("clickable", [])):
            text = elem.get("text", "") or elem.get("content_desc", "") or f"[{elem.get('class', '').split('.')[-1]}]"
            cx, cy = elem.get("center", [0, 0])
            lines.append(f"[{i:02d}] {text}  坐标:({cx},{cy})  ID:{elem.get('resource_id','')}")
        return "\n".join(lines)

    def save_state(self, state_name: str) -> str:
        """保存当前页面状态"""
        state_dir = self.work_dir / "states" / state_name
        state_dir.mkdir(parents=True, exist_ok=True)
        import shutil
        if os.path.exists(self.screenshot_path):
            shutil.copy(self.screenshot_path, state_dir / "screenshot.png")
        if os.path.exists(self.xml_path):
            shutil.copy(self.xml_path, state_dir / "ui.xml")
        if self.elements:
            with open(state_dir / "elements.json", "w", encoding="utf-8") as f:
                json.dump(self.elements.get("clickable", []), f, ensure_ascii=False, indent=2)
        return str(state_dir)


# ─────────────────────────────────────────
# 高级操作 / Agent 核心
# ─────────────────────────────────────────

class ADBAgent:
    """ADB UI 自动化 Agent 核心"""

    def __init__(self, work_dir: str = "./adb_workspace", serial: str = None):
        self.work_dir = work_dir
        self.serial = serial
        self.snapshot = PageSnapshot(work_dir, serial)
        self.history = []
        self.tree_manager = TreeManager(work_dir)

    def refresh_serial(self):
        """自动选择第一个可用设备"""
        devices = get_devices()
        if devices:
            self.serial = devices[0]
            self.snapshot.serial = self.serial
            print(f"✅ 自动选择设备: {self.serial}")
            return True
        return False

    def select_device(self, serial: str) -> bool:
        """切换当前控制的设备"""
        devices = get_devices()
        if serial in devices:
            self.serial = serial
            self.snapshot.serial = serial
            print(f"✅ 已切换设备: {serial}")
            return True
        print(f"❌ 设备 {serial} 未连接")
        return False

    def connect_wifi(self, ip_port: str) -> dict:
        """WiFi 连接设备，返回结果字典"""
        code, out, err = run_adb(["connect", ip_port])
        success = "connected" in out.lower() or "already" in out.lower()
        return {"success": success, "stdout": out.strip(), "stderr": err.strip(), "ip_port": ip_port}

    def disconnect_device(self, serial: str = None) -> dict:
        """断开设备"""
        target = serial or self.serial
        # 如果是 IP 设备，用 adb disconnect
        code, out, err = run_adb(["disconnect", target])
        return {"success": code == 0, "stdout": out.strip(), "stderr": err.strip()}

    def status(self) -> dict:
        """获取设备状态"""
        devices = get_devices()
        w, h = get_screen_size(self.serial)
        pkg = get_current_package(self.serial)
        return {
            "devices": devices,
            "current_device": self.serial,
            "screen_size": f"{w}x{h}",
            "screen_w": w,
            "screen_h": h,
            "current_package": pkg,
            "server_time": time.strftime("%H:%M:%S")
        }

    def capture(self) -> bool:
        """抓取当前页面"""
        return self.snapshot.capture()

    def click_by_text(self, text: str, wait_ms: int = 500) -> bool:
        """根据文字内容点击元素"""
        elements = self.snapshot.elements.get("flat", [])
        elem = find_element_by_text(elements, text)
        if elem:
            cx, cy = elem["center"]
            print(f"🖱️ 点击 '{text}' @ ({cx},{cy})")
            ok = tap(cx, cy, self.serial)
            if ok:
                self.history.append({"action": "tap", "text": text, "x": cx, "y": cy})
                time.sleep(wait_ms / 1000)
            return ok
        print(f"❌ 未找到元素: '{text}'")
        return False

    def click_by_index(self, index: int, wait_ms: int = 500) -> bool:
        """根据可点击元素索引点击"""
        clickable = self.snapshot.elements.get("clickable", [])
        if 0 <= index < len(clickable):
            elem = clickable[index]
            cx, cy = elem["center"]
            text = elem.get("text") or elem.get("content_desc") or f"element[{index}]"
            print(f"🖱️ 点击 [{index}] '{text}' @ ({cx},{cy})")
            ok = tap(cx, cy, self.serial)
            if ok:
                self.history.append({"action": "tap_index", "index": index, "text": text, "x": cx, "y": cy})
                time.sleep(wait_ms / 1000)
            return ok
        print(f"❌ 索引越界: {index}, 共 {len(clickable)} 个可点击元素")
        return False

    def click_xy(self, x: int, y: int, wait_ms: int = 500) -> bool:
        """直接点击坐标"""
        print(f"🖱️ 点击坐标 ({x},{y})")
        ok = tap(x, y, self.serial)
        if ok:
            self.history.append({"action": "tap_xy", "x": x, "y": y})
            time.sleep(wait_ms / 1000)
        return ok

    def run_flow(self, steps: list) -> list:
        """执行多步操作流程"""
        results = []
        for i, step in enumerate(steps):
            action = step.get("action", "")
            print(f"\n▶ 步骤 {i+1}: {action}")
            if action == "capture":
                ok = self.capture()
                results.append({"step": i+1, "action": action, "success": ok})
            elif action == "click_text":
                ok = self.click_by_text(step["text"], step.get("wait_ms", 800))
                results.append({"step": i+1, "action": action, "text": step["text"], "success": ok})
            elif action == "click_index":
                ok = self.click_by_index(step["index"], step.get("wait_ms", 800))
                results.append({"step": i+1, "action": action, "index": step["index"], "success": ok})
            elif action == "click_xy":
                ok = self.click_xy(step["x"], step["y"], step.get("wait_ms", 500))
                results.append({"step": i+1, "action": action, "success": ok})
            elif action == "back":
                ok = press_back(self.serial)
                time.sleep(step.get("wait_ms", 500) / 1000)
                results.append({"step": i+1, "action": action, "success": ok})
            elif action == "home":
                ok = press_home(self.serial)
                time.sleep(0.5)
                results.append({"step": i+1, "action": action, "success": ok})
            elif action == "swipe":
                ok = swipe(step["x1"], step["y1"], step["x2"], step["y2"],
                          step.get("duration_ms", 300), self.serial)
                time.sleep(step.get("wait_ms", 300) / 1000)
                results.append({"step": i+1, "action": action, "success": ok})
            elif action == "input":
                ok = input_text(step["text"], self.serial)
                results.append({"step": i+1, "action": action, "text": step["text"], "success": ok})
            elif action == "launch":
                ok = launch_app(step["package"], step.get("activity"), self.serial)
                time.sleep(step.get("wait_ms", 2000) / 1000)
                results.append({"step": i+1, "action": action, "package": step["package"], "success": ok})
            elif action == "save_state":
                path = self.snapshot.save_state(step["name"])
                print(f"💾 状态已保存: {path}")
                results.append({"step": i+1, "action": action, "name": step["name"], "path": path, "success": True})
            elif action == "wait":
                time.sleep(step.get("ms", 1000) / 1000)
                results.append({"step": i+1, "action": action, "success": True})
            elif action == "print_summary":
                print(self.snapshot.get_summary())
                results.append({"step": i+1, "action": action, "success": True})
            else:
                print(f"⚠️ 未知操作: {action}")
                results.append({"step": i+1, "action": action, "success": False, "error": "unknown action"})
        return results

    def export_report(self, output_path: str = None) -> str:
        """导出操作报告"""
        if not output_path:
            output_path = os.path.join(self.work_dir, "report.json")
        report = {
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
            "device": self.serial,
            "history": self.history,
            "elements_captured": self.snapshot.elements.get("total_count", 0)
        }
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
        return output_path


# ─────────────────────────────────────────
# Server 模式 (给 Web 界面用)
# ─────────────────────────────────────────

def run_server(agent: ADBAgent, port: int = 8765):
    """启动 HTTP API 服务器，供前端调用"""
    from http.server import HTTPServer, BaseHTTPRequestHandler
    import urllib.parse

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def _send_json(self, data, code=200):
            body = json.dumps(data, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Content-Length", len(body))
            self.end_headers()
            self.wfile.write(body)

        def _send_file(self, path, mime="image/png"):
            if not os.path.exists(path):
                self._send_json({"error": "file not found"}, 404)
                return
            with open(path, "rb") as f:
                data = f.read()
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Content-Length", len(data))
            self.end_headers()
            self.wfile.write(data)

        def do_OPTIONS(self):
            self.send_response(200)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.end_headers()

        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            params = dict(urllib.parse.parse_qsl(parsed.query))

            if path == "/api/status":
                self._send_json(agent.status())

            elif path == "/api/devices":
                # 设备列表（含详细信息）
                devices = get_devices()
                device_info = []
                for d in devices:
                    w, h = get_screen_size(d)
                    pkg = get_current_package(d)
                    device_info.append({
                        "serial": d,
                        "screen_size": f"{w}x{h}",
                        "current_package": pkg,
                        "is_current": d == agent.serial
                    })
                self._send_json({
                    "devices": device_info,
                    "current_device": agent.serial,
                    "count": len(devices)
                })

            elif path == "/api/capture":
                ok = agent.capture()
                self._send_json({
                    "success": ok,
                    "screenshot": "/api/screenshot",
                    "xml": "/api/xml",
                    "summary": agent.snapshot.get_summary(),
                    "elements": agent.snapshot.elements.get("clickable", []),
                    "status": agent.status()
                })

            elif path == "/api/screenshot":
                self._send_file(agent.snapshot.screenshot_path)

            elif path == "/api/xml":
                self._send_file(agent.snapshot.xml_path, "application/xml")

            elif path == "/api/elements":
                self._send_json({
                    "clickable": agent.snapshot.elements.get("clickable", []),
                    "total": agent.snapshot.elements.get("total_count", 0)
                })

            elif path == "/api/tap":
                x = int(params.get("x", 0))
                y = int(params.get("y", 0))
                ok = tap(x, y, agent.serial)
                self._send_json({"success": ok, "x": x, "y": y})

            elif path == "/api/back":
                ok = press_back(agent.serial)
                self._send_json({"success": ok})

            elif path == "/api/home":
                ok = press_home(agent.serial)
                self._send_json({"success": ok})

            elif path == "/api/tree":
                self._send_json(agent.tree_manager.get_tree())

            elif path == "/api/tree/export":
                md = agent.tree_manager.export_markdown()
                self.send_response(200)
                self.send_header("Content-Type", "text/markdown; charset=utf-8")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(md.encode("utf-8"))
                return

            elif path == "/api/tree/export_full":
                zip_path = agent.tree_manager.export_full_zip()
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                fname = os.path.basename(zip_path)
                self.send_header("Content-Disposition", f'attachment; filename="{fname}"')
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Expose-Headers", "Content-Disposition")
                with open(zip_path, "rb") as f:
                    data = f.read()
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return

            elif path.startswith("/api/tree/node_screenshot"):
                node_id = params.get("node_id", "")
                node = agent.tree_manager.get_node(node_id)
                if node and node.screenshot_rel:
                    fpath = os.path.join(agent.work_dir, node.screenshot_rel)
                    if os.path.exists(fpath):
                        self._send_file(fpath)
                    else:
                        self._send_json({"error": "screenshot file not found"}, 404)
                else:
                    self._send_json({"error": "node not found or no screenshot"}, 404)

            else:
                self._send_json({"error": "not found", "path": path}, 404)

        def do_POST(self):
            length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(length).decode() if length else "{}"
            try:
                data = json.loads(body) if body else {}
            except json.JSONDecodeError:
                data = {}

            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path

            if path == "/api/flow":
                steps = data.get("steps", [])
                results = agent.run_flow(steps)
                self._send_json({"results": results})

            elif path == "/api/input":
                text = data.get("text", "")
                ok = input_text(text, agent.serial)
                self._send_json({"success": ok})

            elif path == "/api/click_text":
                text = data.get("text", "")
                ok = agent.click_by_text(text)
                self._send_json({"success": ok})

            elif path == "/api/launch":
                pkg = data.get("package", "")
                ok = launch_app(pkg, serial=agent.serial)
                self._send_json({"success": ok})

            elif path == "/api/connect_wifi":
                ip_port = data.get("ip_port", "")
                result = agent.connect_wifi(ip_port)
                self._send_json(result)

            elif path == "/api/select_device":
                serial = data.get("serial", "")
                ok = agent.select_device(serial)
                self._send_json({"success": ok, "serial": serial})

            elif path == "/api/disconnect":
                serial = data.get("serial")
                result = agent.disconnect_device(serial)
                self._send_json(result)

            elif path == "/api/refresh_serial":
                # 重新扫描设备并自动选择
                ok = agent.refresh_serial()
                self._send_json({"success": ok, "serial": agent.serial})

            elif path == "/api/tree/add_root":
                screenshot_rel = data.get("screenshot_rel", "screenshot.png")
                elements = data.get("elements", [])
                root_id = agent.tree_manager.add_root(screenshot_rel, elements)
                self._send_json({"success": True, "root_id": root_id})

            elif path == "/api/tree/add_child":
                parent_id = data.get("parent_id", "")
                screenshot_rel = data.get("screenshot_rel", "")
                elements = data.get("elements", [])
                click_action = data.get("click_action", {})
                try:
                    new_id = agent.tree_manager.add_child(parent_id, screenshot_rel, elements, click_action)
                    self._send_json({"success": True, "new_node_id": new_id})
                except ValueError as e:
                    self._send_json({"success": False, "error": str(e)}, 400)

            elif path == "/api/tree/click_and_capture":
                parent_id = data.get("parent_id", "")
                x = int(data.get("x", 0))
                y = int(data.get("y", 0))
                el = data.get("element", {})
                wait_ms = int(data.get("wait_ms", 800))
                # 1. 点击
                ok = tap(x, y, agent.serial)
                if not ok:
                    self._send_json({"success": False, "error": "tap failed"})
                    return
                time.sleep(wait_ms / 1000)
                # 2. 截取新页面
                agent.capture()
                # 3. 复制截图到持久化路径
                import shutil
                ts = time.strftime("%Y%m%d_%H%M%S")
                saved_name = f"screenshot_{ts}_{agent.tree_manager._counter+1:04d}.png"
                saved_path = os.path.join(agent.work_dir, saved_name)
                shutil.copy(agent.snapshot.screenshot_path, saved_path)
                # 4. 记录点击动作
                click_action = {
                    "x": x, "y": y,
                    "text": el.get("text", ""),
                    "content_desc": el.get("content_desc", ""),
                    "index": el.get("index", -1),
                    "bounds": el.get("bounds", []),
                    "class": el.get("class", ""),
                    "element": el
                }
                # 5. 添加子节点
                new_id = agent.tree_manager.add_child(
                    parent_id, saved_name,
                    agent.snapshot.elements.get("clickable", []),
                    click_action
                )
                self._send_json({
                    "success": True,
                    "new_node_id": new_id,
                    "screenshot_rel": saved_name,
                    "elements": agent.snapshot.elements.get("clickable", []),
                    "summary": agent.snapshot.get_summary(),
                })

            elif path == "/api/tree/rename":
                node_id = data.get("node_id", "")
                name = data.get("name", "")
                ok = agent.tree_manager.rename_node(node_id, name)
                self._send_json({"success": ok, "node_id": node_id, "name": name})

            elif path == "/api/tree/notes":
                node_id = data.get("node_id", "")
                notes = data.get("notes", "")
                ok = agent.tree_manager.set_notes(node_id, notes)
                self._send_json({"success": ok, "node_id": node_id})

            elif path == "/api/tree/delete":
                node_id = data.get("node_id", "")
                ok = agent.tree_manager.delete_node(node_id)
                self._send_json({"success": ok, "node_id": node_id})

            elif path == "/api/tree/clear":
                agent.tree_manager.clear()
                self._send_json({"success": True})

            else:
                self._send_json({"error": "not found", "path": path}, 404)

    print(f"🌐 API 服务器启动在 http://localhost:{port}")
    HTTPServer(("", port), Handler).serve_forever()


# ─────────────────────────────────────────
# CLI 交互模式
# ─────────────────────────────────────────

def print_help():
    print("""
ADB UI Agent 命令行模式
========================
help          - 显示帮助
status        - 设备状态
connect [ip]  - 连接设备 (USB 留空, WiFi 填 IP:端口)
capture       - 抓取当前页面
summary       - 显示页面元素摘要
click <文字>  - 点击包含该文字的元素
index <数字>  - 点击第N个可点击元素
xy <x> <y>   - 点击坐标
back          - 返回
home          - 回主页
swipe <方向>  - 滑动 (up/down/left/right)
input <文字>  - 输入文字
launch <包名> - 启动APP
save <名称>   - 保存当前页面状态
flow <文件>   - 执行 JSON 流程文件
export        - 导出操作报告
quit          - 退出
""")


def run_cli(agent: ADBAgent):
    print("🤖 ADB UI Agent 已启动，输入 help 查看帮助")
    while True:
        try:
            cmd = input("\n>>> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not cmd:
            continue
        parts = cmd.split(maxsplit=1)
        action = parts[0].lower()
        arg = parts[1] if len(parts) > 1 else ""
        if action in ("quit", "exit"):
            break
        elif action == "help":
            print_help()
        elif action == "status":
            s = agent.status()
            for k, v in s.items():
                print(f"  {k}: {v}")
        elif action == "connect":
            if arg:
                result = agent.connect_wifi(arg)
                print(f"WiFi连接: {result}")
            else:
                agent.refresh_serial()
        elif action == "capture":
            ok = agent.capture()
            if ok:
                print(f"✅ 截图: {agent.snapshot.screenshot_path}")
                print(f"✅ XML: {agent.snapshot.xml_path}")
        elif action == "summary":
            print(agent.snapshot.get_summary())
        elif action == "click":
            agent.click_by_text(arg)
        elif action == "index":
            agent.click_by_index(int(arg))
        elif action == "xy":
            x, y = map(int, arg.split())
            agent.click_xy(x, y)
        elif action == "back":
            press_back(agent.serial)
        elif action == "home":
            press_home(agent.serial)
        elif action == "swipe":
            w, h = get_screen_size(agent.serial)
            dirs = {
                "up": (w//2, h*3//4, w//2, h//4),
                "down": (w//2, h//4, w//2, h*3//4),
                "left": (w*3//4, h//2, w//4, h//2),
                "right": (w//4, h//2, w*3//4, h//2),
            }
            if arg in dirs:
                swipe(*dirs[arg], 400, agent.serial)
        elif action == "input":
            input_text(arg, agent.serial)
        elif action == "launch":
            launch_app(arg, serial=agent.serial)
        elif action == "save":
            path = agent.snapshot.save_state(arg or "unnamed")
            print(f"💾 已保存到: {path}")
        elif action == "flow":
            try:
                with open(arg, "r", encoding="utf-8") as f:
                    steps = json.load(f)
                results = agent.run_flow(steps)
                print("\n=== 流程执行结果 ===")
                for r in results:
                    status = "✅" if r["success"] else "❌"
                    print(f"  {status} 步骤{r['step']}: {r['action']}")
            except Exception as e:
                print(f"❌ 流程执行失败: {e}")
        elif action == "export":
            path = agent.export_report()
            print(f"📄 报告已导出: {path}")
        else:
            print(f"未知命令: {action}, 输入 help 查看帮助")


# ─────────────────────────────────────────
# 入口
# ─────────────────────────────────────────

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="ADB UI 自动化 Agent")
    parser.add_argument("--serial", "-s", help="设备序列号")
    parser.add_argument("--work-dir", "-d", default="./adb_workspace", help="工作目录")
    parser.add_argument("--server", action="store_true", help="启动 HTTP API 服务器")
    parser.add_argument("--port", "-p", type=int, default=8765, help="服务器端口")
    parser.add_argument("--flow", "-f", help="执行 JSON 流程文件")
    parser.add_argument("--connect", "-c", help="连接 WiFi 设备 (IP:端口)")
    args = parser.parse_args()

    agent = ADBAgent(work_dir=args.work_dir, serial=args.serial)

    if args.connect:
        result = agent.connect_wifi(args.connect)
        print(f"连接结果: {result}")
    elif not args.serial:
        # 自动检测设备
        devices = get_devices()
        if devices:
            agent.serial = devices[0]
            agent.snapshot.serial = devices[0]
            print(f"✅ 自动选择设备: {agent.serial}")
        else:
            print("⚠️  未检测到设备，请连接手机后重试")
            print("   USB模式: 手机开启开发者模式 → USB调试")
            print("   WiFi模式: python adb_agent.py --connect 192.168.x.x:5555")
            sys.exit(1)

    if args.flow:
        with open(args.flow, "r", encoding="utf-8") as f:
            steps = json.load(f)
        results = agent.run_flow(steps)
        print(json.dumps(results, ensure_ascii=False, indent=2))
    elif args.server:
        run_server(agent, args.port)
    else:
        run_cli(agent)
