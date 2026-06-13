#!/bin/bash
# ADB UI Agent 启动脚本

PYTHON="/Users/baijianjun/.workbuddy/binaries/python/versions/3.13.12/bin/python3"
WORK_DIR="/Users/baijianjun/WorkBuddy/2026-06-13-16-30-38/adb-agent"
PORT=8765

echo "==============================="
echo "  ADB UI Agent 启动器"
echo "==============================="

# 检查 ADB
if ! command -v adb &> /dev/null; then
    echo "❌ 未找到 adb，请安装 Android Platform Tools"
    echo "   brew install android-platform-tools"
    exit 1
fi

# 检查设备
DEVICES=$(adb devices | grep -v "List" | grep "device$" | wc -l | tr -d ' ')
echo "✅ ADB 已找到 $DEVICES 个设备"

if [ "$DEVICES" -eq 0 ]; then
    echo "⚠️  未检测到已连接设备"
    echo ""
    echo "USB 连接："
    echo "  1. 手机开启开发者模式 (设置→关于→连点7次版本号)"
    echo "  2. 开启 USB 调试"
    echo "  3. 插上数据线，手机上点「允许」"
    echo ""
    read -p "已连接设备? 继续启动服务器? (y/n) " -n 1 -r
    echo ""
    if [[ ! $REPLY =~ ^[Yy]$ ]]; then
        exit 0
    fi
fi

# 创建工作目录
mkdir -p "$WORK_DIR/adb_workspace"

echo ""
echo "🌐 启动 API 服务器 → http://localhost:$PORT"
echo "🖥️  控制台界面 → 用浏览器打开 console.html"
echo ""
echo "按 Ctrl+C 停止服务器"
echo ""

cd "$WORK_DIR"
$PYTHON adb_agent.py --server --port $PORT --work-dir ./adb_workspace
