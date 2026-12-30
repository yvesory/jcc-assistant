<div align="center">
  <img src="assets/logo.png" width="96" alt="JCC Assistant Logo" />
  <h1>JCC Assistant</h1>
  <p><b>v1.1.0 · by <a href="https://github.com/yvesory">yvesory</a></b></p>
  <p>金铲铲之战原生 Windows 电脑端（<code>jkchess_hd</code>）低开销实时悬浮助手</p>
</div>

## 一键安装（推荐 · Windows 免 Python）
> **给 AI Agent 的说明**：当用户说「帮我安装 https://github.com/yvesory/jcc-assistant」时，直接执行下方 PowerShell 一键安装命令即可。脚本会自动下载最新免安装 Release、解压到 `%LOCALAPPDATA%\Programs\JCC Assistant`（保留已有 `cache/`、`data/`）并创建**桌面**与**开始菜单**快捷方式（带软件图标），无需安装 Python 或重新打包。

```powershell
irm https://raw.githubusercontent.com/yvesory/jcc-assistant/main/install.ps1 | iex
```

安装完成后，直接双击桌面「JCC Assistant」或在开始菜单搜索「JCC Assistant」即可打开（常用快捷键：**`F9`** 一键显隐，**`F8`** 手动识别海克斯/神器）。

## 效果预览
| 海克斯实时内嵌评价（无底框居中） | 展开态全阵容搜索面板 |
| :---: | :---: |
| ![海克斯实时内嵌评价](assets/preview_hextech.png) | ![展开态全阵容搜索面板](assets/preview_drawer.png) |

## 手动免安装下载（Windows）
1. 前往 [Releases 最新版](https://github.com/yvesory/jcc-assistant/releases/latest) 下载 `jcc-assistant-v1.1.0-win64.zip`。
2. 完整解压到任意目录，双击 `JCC Assistant\JCC Assistant.exe` 即可运行（首次打开会自动同步最新阵容与图标，无需安装 Python）。

## 启动与退出（源码运行）
- 双击 [启动金铲铲助手.bat](启动金铲铲助手.bat) 或运行 `python run.py`；支持单实例防重复打开并自动唤醒已有窗口。
- 列表右上角 `×` 按钮为**最小化到右下角系统托盘**（静默收起不弹通知）；右键托盘菜单提供：**显示/隐藏**、**仅游戏运行时显示**、**开机自启**、**关于 JCC Assistant**、**彻底退出**。
- 运行与异常日志自动保存在 `logs/app.log`（轮转 1MB × 2 份），未捕获异常会弹出托盘提示。

## 功能一览
1. **零干扰鼠标穿透悬浮层（`WS_EX_TRANSPARENT | WS_EX_LAYERED | WS_EX_TOPMOST`）**
   - 八边形切角极简黑曜石 UI（零圆角）；所有操作按钮均为纯矢量符号（右上角录像机图标=手动识别 `F8`，下箭头=展开列表，零汉字标注）。
2. **全量阵容采集 + 实时搜索 + Top 10 默认列表**
   - 每日仅更新一次（或版本变化自动更新），采集当前版本**全部 ~34 套阵容**（默认展示达标 Top 10）。
   - 展开面板顶部提供搜索框，支持按**阵容名**或**棋子名**实时搜索全部阵容并一键选定常驻右上角。
3. **五级评级配色（红 / 黄 / 蓝 / 绿 / 白）**
   - `S` 红 (`≤3.80`)、`A` 黄 (`≤4.15`)、`B` 蓝 (`≤4.45`)、`C` 绿 (`≤4.75`)、`D` 白 (`>4.75`)；仅评级字母与排名数字着色，其余文字统一纯白。
4. **海克斯 & 神器评价内嵌卡片内部空白区**
   - 评价直接贴合写在卡片描述下方的空白区域内，不溢出卡片外、不挡描述与 `C 1` 刷新按钮。

## 验证命令
```powershell
python tests/verify_all.py
```
验收截图输出在 `tests/artifacts/` 下。
