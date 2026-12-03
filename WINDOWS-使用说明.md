# Windows + VSCode 启动指南(依赖全部在 D 盘,不装 C 盘)

## 你刚才遇到的问题

你用了 `bash scripts/xxx.sh`。在 Windows 上,`bash` 会把命令转发给 **WSL(残缺的 Linux 子系统)**,于是报错:

- `ensurepip is not available` / `apt install python3-venv` —— 这是 WSL 里的 Linux Python,不是你装的 Windows Python。
- `npm: command not found` —— WSL 里没装 Node。

**解决办法:不要用 bash,用 Windows 原生 PowerShell。** 本项目已提供 `.ps1` 脚本。

---

## 一次性准备

### 1. 确认 Python(你已装)
在 PowerShell 里:
```powershell
python --version
```
能打印版本号即可(3.11+)。

### 2. 安装 Node.js(前端需要,可装到 D 盘)
- 下载 LTS:https://nodejs.org/en/download
- 安装时在 "Destination Folder" 一步可改成 `D:\Program Files\nodejs`(想省 C 盘就改)。
- 装完**新开**一个 PowerShell,执行 `node -v` 和 `npm -v` 能打印版本即可。
> 只做后端、暂时不看网页的话,这步可以先跳过。

### 3. 允许运行本地脚本(只需一次)
PowerShell 默认可能禁止运行 .ps1。用下面命令放开(仅对当前用户,安全):
```powershell
Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned
```
输入 `Y` 回车。

---

## 启动(VSCode 里开两个终端)

在 VSCode 打开项目文件夹 `D:\Work\用AI创造\多agent协作聊天系统\council-ai`,
然后菜单 Terminal → New Terminal(确认右上角是 **PowerShell**,不是 WSL/bash)。

### 推荐：一个终端同时开前后端
```powershell
.\scripts\dev-all.ps1
```
启动后自行打开 http://localhost:5173 （**不会**自动开浏览器）。`Ctrl+C` 同时停止。

### 或：终端 A —— 后端
```powershell
.\scripts\dev-backend.ps1
```
首次会自动:在 D 盘项目内建 `.venv`、把 pip 缓存指到 `.\.cache\pip`、装依赖、启动服务。
看到 `Uvicorn running on http://127.0.0.1:8000` 就成了。浏览器打开 http://127.0.0.1:8000/healthz 应返回 JSON。

### 终端 B —— 前端(按 VSCode 里的 + 号再开一个 PowerShell)
```powershell
.\scripts\dev-frontend.ps1
```
首次会 `npm install`(node_modules 在 D 盘项目内)、npm 缓存指到 `.\.cache\npm`。
看到 Vite 地址后,浏览器打开 http://localhost:5173 —— 应显示绿点"后端连接正常"。

---

## 依赖到底装在哪(确认不占 C 盘)

| 内容 | 位置 | 是否在 C 盘 |
| --- | --- | --- |
| Python 虚拟环境 + 后端库 | `council-ai\.venv\`(D 盘) | 否 |
| pip 下载缓存 | `council-ai\.cache\pip\`(D 盘) | 否 |
| 前端 node_modules | `council-ai\web\node_modules\`(D 盘) | 否 |
| npm 缓存 | `council-ai\.cache\npm\`(D 盘) | 否 |
| Python 运行时本体 | 你安装 Python 时选的目录 | 取决于你(仅运行时,几十 MB) |
| Node.js 运行时本体 | 安装时可选 D:\Program Files\nodejs | 取决于你 |

> 说明:项目文件和所有"依赖包"都在 D 盘。只有 Python/Node 这两个"运行时本体"看你安装时选的目录——那是程序本身、不是项目依赖,想省 C 盘可在各自安装器里改到 D 盘。

---

## 手动命令(万一脚本被拦,可逐条粘贴)

后端:
```powershell
cd D:\Work\用AI创造\多agent协作聊天系统\council-ai
$env:PIP_CACHE_DIR = "$PWD\.cache\pip"
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r app\requirements.txt
$env:PYTHONPATH = "$PWD"
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000
```

前端(另一个终端):
```powershell
cd D:\Work\用AI创造\多agent协作聊天系统\council-ai\web
$env:NPM_CONFIG_CACHE = "$PWD\..\.cache\npm"
npm install
npm run dev
```

---

## 常见报错

- **又出现 `wsl:` 开头的提示** → 你还在用 bash。改用 PowerShell 终端,命令用 `.\scripts\dev-backend.ps1`。
- **`无法加载文件 ... 因为在此系统上禁止运行脚本`** → 执行上面"第 3 步"的 Set-ExecutionPolicy;或改用"手动命令"逐条粘贴。
- **`python 不是内部或外部命令`** → Python 没进 PATH,重装 Python 时勾选 "Add python.exe to PATH"。
- **`npm 不是内部或外部命令`** → Node.js 没装或没重开终端,见"一次性准备第 2 步"。
- **后端启动了但前端显示"后端不可达"** → 确认终端 A 的后端还开着,且是 8000 端口。
