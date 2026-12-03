# PhotonMap Windows 安装包构建指南

## 概述

本文档介绍如何构建 PhotonMap 的 Windows 安装包，提供多种方案：

### 方案对比

| 方案 | 文件大小 | 依赖 | 推荐场景 |
|------|---------|------|----------|
| **主安装程序** | ~15-20 MB | 无 | 分发给最终用户 |
| **Inno Setup 构建** | ~45-50 MB | 需要 Inno Setup | 开发者构建 |
| **自包含构建器** | ~10 MB | 需要 Python | 开发环境 |

## 推荐方案：主安装程序（setup.exe）

**这是最简单的方案**，生成的 `PhotonMap_Master_Setup.exe` 是一个完全独立的文件，包含所有必要组件。

## 前提条件

1. **Python 环境** - 确保已构建目录版本
   - 运行 `.venv\Scripts\python.exe -m PyInstaller packaging\photonmap.spec`

2. **Inno Setup** - 构建脚本会自动安装
   - 如果系统未安装，构建脚本会自动下载并安装
   - 需要网络连接才能自动安装

## 构建步骤

### 方法一：构建主安装程序（推荐，最简单）

1. 打开命令提示符（cmd）
2. 进入项目目录
3. 运行批处理文件：
   ```
   packaging\build_master_setup.bat
   ```

**这将生成 `dist\PhotonMap_Master_Setup.exe`**，这是一个完全独立的安装程序。

### 方法二：使用 Inno Setup 构建（需要 Inno Setup）

1. 打开命令提示符（cmd）
2. 进入项目目录
3. 运行批处理文件：
   ```
   packaging\build_installer.bat
   ```

### 方法三：使用 PowerShell 构建

1. 打开 PowerShell
2. 进入项目目录
3. 运行 PowerShell 脚本：
   ```powershell
   .\packaging\build_installer.ps1
   ```

### 方法四：手动构建（高级用户）

1. 打开命令提示符
2. 确保 Inno Setup 已添加到系统 PATH
3. 运行：
   ```
   iscc packaging\photonmap.iss
   ```

## 输出文件

### 主安装程序（推荐）
- `dist\PhotonMap_Master_Setup.exe` - 完全独立的安装程序（15-20 MB）
  - 包含所有必要组件
  - 无需额外依赖
  - 可直接分发给用户

### Inno Setup 安装包
- `dist\PhotonMap_Setup_<版本号>.exe` - 标准 Inno Setup 安装包（45-50 MB；版本号取自 `packaging/photonmap.iss` 的 `MyAppVersion`）
  - 需要系统有 Inno Setup 支持
  - 体积较小，但需要依赖

## 主安装程序特性

- ✅ **完全独立** - 无需任何依赖
- ✅ **自动下载** - 自动下载 Inno Setup（只从官方 GitHub 发布页取，校验 SHA-256 与数字签名）
- ✅ **用户友好** - 简单的一键安装
- ✅ **跨平台构建** - 支持 Windows 10/11
- ✅ **包含所有组件** - Python、依赖库、模板文件
- ✅ **标准 Windows 安装体验** - 快捷方式、注册表、卸载支持

## Inno Setup 安装包特性

- ✅ 支持 64-bit Windows 系统
- ✅ 中文和英文界面
- ✅ 自动创建桌面和开始菜单快捷方式
- ✅ 注册表集成
- ✅ 完整的卸载支持
- ✅ LZMA 压缩，体积小
- ✅ 安装后自动运行程序

## 故障排除

### 问题：未找到 iscc.exe
**解决方案**：
构建脚本会自动检测并安装 Inno Setup。如果自动安装失败：
1. 手动下载 Inno Setup: https://jrsoftware.org/isinfo.php
2. 运行安装程序，选择默认选项
3. 重新运行构建脚本

### 问题：未找到 PhotonMap.exe
**解决方案**：
1. 确保已运行 PyInstaller 构建目录版本
2. 检查 `dist\PhotonMap\PhotonMap.exe` 是否存在

### 问题：构建失败
**解决方案**：
1. 检查是否有足够的磁盘空间
2. 确保所有输入文件都存在
3. 查看错误信息并相应修复

## 安装包大小

- 原始目录版本：~162 MB
- Inno Setup 安装包：~45-50 MB（LZMA 压缩）

## 注意事项

1. 安装包需要管理员权限才能安装
2. 首次运行时，请将带有 GPS 信息的照片拖放到程序窗口
3. 卸载时将删除所有安装的文件
