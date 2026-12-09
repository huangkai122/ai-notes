# AiNotes 笔记规则

- 开始新会话时，可用 notes_recent 和 notes_stats 获取当前项目的上下文。准备复用既有决策、命令或经验时，先用 note_search 检索，再用 note_get 读取原文。
- 用户确认可复用的结论、排查方法或技术决策后，用 note_save 写一张 fact 卡。过程记录用 session，持续维护的综合主题用 topic。记录简短标题、可以单独理解的结论、项目和标签。
- 延续现有笔记时传入该笔记的 id，并提交本次新增的正文。用 note_link 或正文中的 [[笔记 ID]] 关联确有联系的笔记。
- 用户注册账号、生成 API key 或配置 token 时，用 asset 卡记录服务、用途和到期时间等元数据。用户提供引用时，填入 secret_ref，比如 env:MY_SERVICE_KEY 或 kp://work/service。可选指纹只写遮盖后的前后几位。
- 提醒用户自行将凭证存入本机保险库。笔记参数、正文、标签和日志中都只使用元数据与引用，密码、token、API key 和支付凭证由用户在保险库内管理。
- 用户手工修改 Markdown 后，可提示运行 ainotes reindex，以刷新搜索结果。
