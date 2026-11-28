# PhotonMap Windows 安装包构建指南（国内版）

## 概述

本文档介绍如何在国内网络环境下构建 PhotonMap 的 Windows 安装包。

## 🌐 网络环境说明

### 不需要翻墙的情况
- ✅ Inno Setup 官网可以直接访问
- ✅ PyPI 使用国内镜像源
- ✅ 所有依赖包都可以在国内下载

### 国内镜像源配置
- Python 包管理器使用清华镜像源（只影响 pip 装依赖，不影响我们下载可执行文件）
- Inno Setup 安装包**只从官方 GitHub 发布页下载**，不经过任何第三方镜像
- 下载后会校验 SHA-256 与数字签名，对不上就直接删掉、不执行

## 🚀 构建步骤

### 推荐方法：使用国内版构建脚本

1. 打开命令提示符（cmd）
2. 进入项目目录
3. 运行国内版构建脚本：
   ```cmd
   packaging\build_master_setup_cn.bat
   ```

### 其他方法

#### 方法二：使用标准构建脚本
```cmd
packaging\build_master_setup.bat
```

#### 方法三：手动构建
1. 确保已安装 Python 3.10+
2. 配置国内镜像源：
   ```cmd
   pip config set global.index-url https://pypi.tuna.tsinghua.edu.cn/simple
   ```
3. 安装依赖：
   ```cmd
   pip install pyinstaller requests
   ```
4. 运行构建：
   ```cmd
   python packaging\create_master_setup.py
   ```

## 📦 输出文件

### 主安装程序（推荐）
- `dist\PhotonMap_Master_Setup.exe` - 完全独立的安装程序
  - 文件大小：约 15-20 MB
  - 无需任何依赖
  - 可直接分发给用户

## 🔧 国内网络优化

### 下载源与校验
Inno Setup 安装包只从发行方自己的 GitHub 发布页下载：

1. `https://github.com/jrsoftware/issrc/releases/download/is-6_7_4/innosetup-6.7.4.exe`
2. `https://github.com/jrsoftware/issrc/releases/download/is-6_5_4/innosetup-6.5.4.exe`
3. `https://github.com/jrsoftware/issrc/releases/download/is-6_3_2/innosetup-6.3.2.exe`

每个版本都写死了 SHA-256（取自 jrsoftware/issrc 的 Release API），下载后先校验摘要，
再校验 Authenticode 数字签名（发布者必须是 Pyrsys B.V. / JR Software），
**任何一项对不上就把文件删掉、绝不执行**。换版本时记得同步更新摘要。

> 曾经用过的 `jrsoftware.org/download.php/is-6.3.2.exe`、清华镜像、
> `hub.fastgit.xyz` 代理都已下线或不可信，不再使用。

### 依赖包加速
- 使用清华 PyPI 镜像（只用于装 Python 依赖）
- 超时设置：30秒
- 自动重试机制

## ❓ 常见问题

### Q: 提示"连接超时"怎么办？
A: 程序会自动切换镜像源，如果都失败，请：
1. 检查网络连接
2. 尝试使用手机热点
3. 手动下载 Inno Setup

### Q: Python 包下载慢？
A: 已配置国内镜像源，如果仍然慢：
```cmd
pip config set global.index-url https://pypi.douban.com/simple
```

### Q: 安装程序无法运行？
A: 请确保：
1. 使用 Windows 10 或更高版本
2. 以管理员身份运行
3. 关杀毒软件临时

## 📋 系统要求

- **操作系统**：Windows 10 64位 或 Windows 11
- **内存**：至少 4GB RAM
- **磁盘空间**：至少 100MB 可用空间
- **网络**：需要互联网连接（首次构建时）

## 🎯 使用流程

### 对于开发者：
1. 运行 `packaging\build_master_setup_cn.bat`
2. 得到 `dist\PhotonMap_Master_Setup.exe`
3. 分发给用户

### 对于最终用户：
1. 双击 `PhotonMap_Master_Setup.exe`
2. 等待自动下载和安装
3. 按照提示完成安装

## 💡 提示

- 首次构建可能需要一些时间下载依赖
- 构建完成后，生成的安装程序可以离线使用
- 如果遇到问题，可以尝试断开 VPN 后重试