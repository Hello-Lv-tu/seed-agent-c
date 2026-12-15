# 第十四轮 · 换成 FreeHand，能更快修好同一批问题吗？

2026-12-15 · [逐次数据](results/freehand.json) · [Seed 上轮对照](REPAIR.md) · [实验入口](tests/freehand.py) · [隔离适配](tests/freehand_adapter.py)

**公开版通过四次独立验收，论文接口和上一轮 Seed 各通过三次。所有实战会话中，模型都没有主动编辑 transcript.json。** 本轮能确认的差异是公开版调用模型和工具的次数更少。数据不能说明自主压缩导致了提速，也不足以把差异归给某一个参数。

公开版相对 Seed 的累计输入减少 79.5%，缓存未命中减少 33.7%。论文接口累计输入减少 26.8%，未命中反而增加 10.4%。两者要分开看。最明显的反例出现在论文接口的 Go 局部组，42 次请求累计输入 219 万 Token，单次峰值 104,966，超时后目标文件与原版的 SHA-256 相同。该组只有首次检查完成，无法用它衡量改完代码后局部复测的速度。

对 Seed 的建议是先单独验证减少工具往返的效果。保留独立验收，记录模型实际采取的操作。暂不切换桌面默认。

## 交付与独立验收

每个数字是从准备任务到模型交付的秒数，不含事后独立验收。全量和局部指 Agent 执行同一个检查命令时，底层跑完整套件或由 Seed 按依赖选测。无论哪组，最后都只提取目标源码，放回干净项目跑完整测试。Python 验收 931 个测试，Go 验收 5 个包。

|项目与检查方式|Seed 第十三轮|FreeHand 论文接口|FreeHand 公开版|
|---|---:|---:|---:|
|more-itertools 全量|159.66|71.91（补跑）|约 73.21|
|more-itertools 局部|210.16|204.78|约 94.70|
|go-cmp 全量|401.26|283.50|140.29|
|go-cmp 局部|420 秒未交付|420 秒未交付|227.58|

|四场合计|独立通过|模型请求|工具调用|输入 Token|缓存未命中|
|---|---:|---:|---:|---:|---:|
|[Seed](results/repair.json)|3 / 4|137|153|4,097,411|108,675|
|论文接口|3 / 4|90|87|2,997,341|120,029|
|公开版|4 / 4|59|59|837,960|72,008|

## 比较了什么

- 使用 [FreeHand 官方运行时](https://github.com/microsoft/FreeHand/tree/a5e3ebefb17393649549ff855551e4fd74bccadc/src/freehand/runtime)，版本 0.1.5，固定提交 a5e3ebe。核对了[论文 v2 附录 B](https://arxiv.org/html/2612.02442v2) 和[系统提示词](https://github.com/microsoft/FreeHand/blob/a5e3ebefb17393649549ff855551e4fd74bccadc/src/freehand/prompt.md)，合并空白后文本一致。论文实验提交未确认。
- 论文接口使用官方 _tool_specs，仅有 bash(command, timeout_s?)。公开版使用 tool_specs，同一工具额外要求 description。首请求包含任务和工具定义，分别约 735 和 970 Token。论文提到的约 350 Token 只计框架开销，口径不同。
- 两边共用[工单和验收程序](tests/repair.py)，同一历史提交、目标文件、测试和检查命令。模型均为 deepseek-v4.1-flash，非流式 Chat Completions，按 Seed 原设置未显式指定推理强度。FreeHand 官方循环、提示词、工具输出、状态行、上下文编辑和停止逻辑均保留。仅将网络传输改为经宿主转发，断网沙箱内无密钥。原版默认 120 秒的命令上限按上轮调为 90 秒，进程 CPU 60 秒，会话 420 秒。
- 每个会话独立启动。Seed 数据来自上一轮。FreeHand 两批分时启动且部分并发，HTTP 客户端、工具输出截断、会话内临时目录寿命等有差异。每格一次，模型和机器负载均会波动。比较对象是两道 Seed 实战题，未重跑论文的五套官方基准。Token 与运行时估价不等于账单。

## 数据完整性

- 公开版两份 Python 补丁在首次外部验收中断前已经保存。按原文件重新跑，两个套件均通过。因原汇总未写完，表中这两次耗时用请求与工具耗时相加近似，输入和请求数来自逐条记录，缺失字段留空。
- 论文接口 Python 全量首次会话内检查通过，但未取到补丁，无法独立验收。在数据中单列 excluded_py_full，不计入主表。只补跑了这一格。补跑前把提取步骤的进程配额与实验沙箱对齐，先存会话指标，再验收。Python 重验和补跑验收绑定单个 CPU 核，保留原生测试与断言。
- checks 数组为执行数、总数、失败数、秒。go-seed 和 py-seed 中的 seed 代表复用 Seed 的选测工具，模型运行循环仍为 FreeHand。estimated_usd 是官方运行时按内置费率给出的估算，仅供参考。

## 复现

参照[环境说明](HISTORY.md)准备 Linux、Python 3.12、Go、Git、Make 与 Bubblewrap。首次执行会从官方仓库下载固定版本。无需安装 FreeHand 桌面版，也不要把密钥放在沙箱内。

```sh
make history-setup
make freehand-check
```

freehand-check 使用模拟模型响应，在真实官方循环中分别验证两套接口、工具执行、状态行、原生图片块、有效编辑、无效 JSON、接口拒绝回滚和无工具回复停止。图片仅检查消息格式，未测试真实视觉理解。

以下命令分别调用真实模型并消耗额度，使用 Seed 已配置的同一模型。每条运行四个并行会话。可以用 SEED_TRIAL_SECONDS 调整总时限，用 SEED_HTTP_TIMEOUT 调整单次请求超时。

```sh
make freehand-paper
make freehand-live
```

单独补跑可用 `python3 -B tests/freehand.py paper py-full`。每次新建 build/fh-* 目录。公开数据仅保留汇总指标，原始请求、上下文、第三方源码和候选补丁均未上传。
