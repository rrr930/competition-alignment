# 从小红书安装后的接入

市场标识是 `competition-alignment-233`，Skill 的原生调用名是 `competition-alignment`。两者用途不同，安装成功后以 SKILL.md 的 name 调用。

安装智能体负责完成以下步骤，不让用户手工复制文件或安装 Python 包。

1. 使用 RedSkill 官方 CLI 从市场下载并校验；不要用旧本地副本替代在线安装。
2. 核对当前宿主实际发现技能的目录，不将下载完成当成原生注册完成。码道网页端已实测支持用户级 `~/.codeartsdoer/skills/competition-alignment`；仅安装在工作区 `.codeartsdoer/skills/competition-alignment-233` 时原生索引没有加载。读取已安装技能列表/工具说明验证当前宿主；其他宿主使用其正式支持的技能目录。
3. 对码道网页端，在本次检查的工作目录运行 `python "<下载目录>/scripts/connect_codearts.py" --work "<work>"`。该辅助脚本将当前技能内容接入用户级目录，保持 name 对齐；已有不同内容时拒绝覆盖，报告路径供宿主核实是否应更新。它不读取任何账户配置或凭据，也不修改安全设置。
4. 用原生 `skill("competition-alignment")`（或宿主对应工具）实际加载，确认返回内容与本次版本一致。列表出现、手工读取文件及原生调用成功是不同证据。若失败，说明错误，不承诺刷新一定能用。
5. 使用已接入目录中的 `scripts/start.py --work "<work>"` 初始化；同一 work 后续复用。启动器自动创建本次独立环境并检查依赖，随后直接处理用户材料。

首次需要可用的 Python 3.10+ 和依赖下载网络；权限/登录由宿主按需处理，不宣称所有设备零配置。官方 RedSkill CLI 若不支持当前系统，不伪称原版已跑通；可用宿主提供的正式导入能力接入同一市场包，并明确安装方式。
