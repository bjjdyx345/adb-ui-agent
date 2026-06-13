# ADB UI Agent

基于 ADB 的 Android 应用 UI 自动化探索工具。通过连接 Android 设备，抓取应用页面的 XML 元素和截图，支持点击式热区交互，并以**树形结构**录制完整的操作流程，最终导出结构化报告。

## 版本

当前版本：**v0.1**

## 功能特性

- **页面抓取** — 一键获取 Android 应用当前页面的截图（PNG）+ UI 元素树（XML）
- **热区交互** — 基于抓取到的可点击元素，直接点击跳转到下一页
- **树形探索** — 每次点击跳转自动记录为探索树的一个节点，支持多层级深度探索
- **完整录制** — 一键录制模式：点击 → 截图 → 创建节点，全程自动
- **节点管理** — 支持重命名、添加备注、删除节点（级联删除子树）
- **面包屑导航** — 每个节点记录从根到当前的完整路径
- **上下层关系** — 明确标注父节点/子节点、进入方式（点击了什么元素）
- **结构化导出** — 导出 ZIP 包，包含：
  - `report.html` — 可视化报告（内嵌截图，可离线浏览）
  - `report.md` — Markdown 流程说明（含导航路径、元素表格、探索标记）
  - `data.json` — 完整结构化数据（含 `path`、`parent_name`、`children_names`）
  - `screenshots/` — 所有节点的原始截图文件

## 技术架构

```
┌─────────────────────────────────────────────┐
│                  console.html                │
│          (Web 控制台 · 三栏布局)              │
│   左侧: 探索树 │ 中间: 截图+热区 │ 右侧: 元素  │
└──────────────────┬──────────────────────────┘
                   │ HTTP API (localhost:8765)
┌──────────────────▼──────────────────────────┐
│               adb_agent.py                   │
│          (Python 后端 + HTTP Server)          │
│  ┌──────────────────────────────────────┐   │
│  │  TreeManager  (探索树管理)            │   │
│  │  - 节点 CRUD / 路径计算 / 递归删除    │   │
│  │  - Export: Markdown / ZIP / HTML      │   │
│  ├──────────────────────────────────────┤   │
│  │  ADBController  (设备控制)            │   │
│  │  - 截图 / XML 抓取 / 点击 / 滑动      │   │
│  │  - 设备列表 / WiFi 连接 / 断开         │   │
│  └──────────────────────────────────────┘   │
└──────────────────┬──────────────────────────┘
                   │ ADB Protocol
┌──────────────────▼──────────────────────────┐
│              Android 设备                     │
│         (USB / WiFi 连接)                     │
└──────────────────────────────────────────────┘
```

## 环境要求

- **操作系统**：macOS / Linux / Windows（需 ADB 支持）
- **Python**：3.10+
- **ADB**：Android Platform Tools
- **Android 设备**：已开启「开发者模式」和「USB 调试」

## 快速开始

### 1. 安装 ADB

macOS:
```bash
brew install android-platform-tools
```

Linux:
```bash
sudo apt install adb
```

Windows: 下载 [Android Platform Tools](https://developer.android.com/studio/releases/platform-tools) 并添加到 PATH。

### 2. 连接设备

```bash
# USB 连接（手机需开启 USB 调试并授权）
adb devices

# 或通过 WiFi 连接
adb connect <设备IP>:5555
```

### 3. 启动服务

```bash
cd adb-agent
chmod +x start.sh
./start.sh
```

或手动启动：
```bash
python3 adb_agent.py --server --port 8765 --work-dir ./adb_workspace
```

### 4. 打开控制台

浏览器打开 `console.html`，即可在 Web 界面操控设备。

## API 端点

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/status` | 设备连接状态 |
| POST | `/api/capture` | 抓取截图 + UI XML 元素 |
| POST | `/api/click` | 点击指定坐标 |
| POST | `/api/swipe` | 滑动操作 |
| GET | `/api/devices` | 列出已连接设备 |
| POST | `/api/connect` | WiFi 连接设备 |
| POST | `/api/disconnect` | 断开设备 |

### 探索树 API

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/tree` | 获取完整探索树 |
| POST | `/api/tree/add_root` | 添加根节点 |
| POST | `/api/tree/add_child` | 添加子节点 |
| POST | `/api/tree/click_and_capture` | 一键录制（点击+截图+创建节点） |
| POST | `/api/tree/rename` | 重命名节点 |
| POST | `/api/tree/notes` | 设置节点备注 |
| POST | `/api/tree/delete` | 删除节点（级联） |
| POST | `/api/tree/clear` | 清空探索树 |
| GET | `/api/tree/export` | 导出 Markdown 报告 |
| GET | `/api/tree/export_full` | 导出完整 ZIP 包 |

## 快捷键

| 快捷键 | 功能 |
|--------|------|
| `Ctrl + R` | 抓取当前页面 |
| `Ctrl + E` | 开启/关闭录制模式 |

## 项目结构

```
adb-agent/
├── adb_agent.py          # Python 后端（ADB 控制 + HTTP API + 探索树管理）
├── console.html           # Web 控制台前端（单文件、三栏布局）
├── start.sh               # 一键启动脚本
├── adb_workspace/         # 工作目录（截图、XML、临时文件）
├── flows/                 # 流程定义 JSON（旧版）
└── README.md              # 本文件
```

## 使用流程

1. **连接设备** → 在控制台顶部确认设备已连接
2. **抓取页面** → 点击「抓取」或按 `Ctrl+R`，获取当前页面截图和所有可点击元素
3. **进入录制** → 开启「录制模式」开关
4. **点击探索** → 在热区图上点击任意元素，自动跳转 + 截图 + 创建树节点
5. **命名管理** → 在右侧面板为节点命名、添加备注，描述该页面的功能
6. **导出报告** → 完成后点击「导出报告」，下载 ZIP 包

## 版本历史

| 版本 | 日期 | 变更 |
|------|------|------|
| v0.1 | 2026-06-13 | 初始版本：ADB 控制、Web 控制台、树形探索录制、ZIP 导出（HTML+MD+JSON+截图）、面包屑导航、上下层关系标注 |

## License

MIT
