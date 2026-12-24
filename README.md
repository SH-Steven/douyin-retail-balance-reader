# 抖店即时零售门店余额查询

使用 Microsoft Edge 和 Playwright 只读查询指定组织下正常营业门店的货款账户。输出可提现金额、总金额、已冻结金额、待结算金额、账户状态和读取时间。工具不会提现、签约或改绑账户。请仅查询已获授权的门店。

## 在 Windows 上运行

安装 Python 3.12 和 Microsoft Edge，在项目目录打开 PowerShell。

~~~powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:RETAIL_ORGANIZATION = "替换为后台显示的组织全名"
.\.venv\Scripts\python.exe recover.py
~~~

在弹出的独立窗口登录并选择组织。核验后窗口关闭，程序在无头浏览器继续运行。一次运行使用一个独立会话，请勿并发打开同一组织的配置目录。

## 结果与续跑

控制台会显示输出路径。默认文件在 **output/组织标识/小时达门店可提现金额.csv**。零余额保留为 0.00，无法读取的字段留空，请查看读取状态。需自行核对后台门店数量，界面变化或权限限制可能导致列表不完整。

同一输出目录会沿用上次的门店名单和读取记录。若需重新查询最新余额，在运行前设置新的输出根目录，例如在 PowerShell 执行以下命令后重新运行程序。

~~~powershell
$env:RETAIL_OUTPUT_DIR = Join-Path $HOME ("retail-" + (Get-Date -Format yyyyMMdd-HHmmss))
~~~

需要人工处理时检查输出目录的 issues.log。处理后在该目录新建空文件 retry.flag 可通知等待中的程序重试。需要重新登录时退出后重启程序。登录配置位于系统临时目录的 retail-readonly-* 文件夹。请妥善保护登录配置、输出目录和日志，不要上传或分享。

## 页面加载策略

切店回到首页后优先点击“账户管理”，避免再次整页加载。入口不可用时尝试直达账户中心。跳转前后核验门店名称和 ID。设置环境变量 RETAIL_MENU_NAV 为 0 可恢复直达模式。设置 RETAIL_LOW_MEMORY 为 0 可关闭额外资源过滤和主动内存回收。

此独立版不包含业务名单、飞书回填或多机调度。页面选择器依赖平台界面，正式批量使用前请核对样本。
