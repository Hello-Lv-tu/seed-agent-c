# Seed Agent C

一个 C17 编程助手实验。主要研究一个问题：助手改完代码后，哪些旧信息值得继续带着，哪些应该重查？桌面入口提供问答和只读工具，隔离实验程序能执行命令、编辑代码和跑测试。

## 从这里开始讨论

- [两个目标，一次验收](TWO_GOALS.md) · FreeHand 从两行目标出发，途中收到效率要求，独立验收 3/3 通过。[数据](results/two_goals.json) · [源码](tests/two_goals.py)
- [工具结果保留多久](RETENTION.md) · 对照组通过 12/12，自选保留期限组 11/12。累计输入少 8.8%，缓存未命中多约 99%。[逐对数据](results/retention.json) · [实验源码](tests/retention.py)
- [命令说明的五轮对照](DESCRIPTION.md) · 公开版通过 20/20，无说明组 19/20。累计输入少 36.8%，缓存未命中少 0.3%。[逐对数据](results/description.json) · [实验源码](tests/description.py)
- [FreeHand 与 Seed 同题实战](FREEHAND.md) · 公开版 4/4，按论文还原的接口与 Seed 各 3/4。实战中未观察到模型主动编辑上下文。[实验代码](tests/freehand.py) · [逐次数据](results/freehand.json)
- [Seed 直接修真实项目](REPAIR.md) · 两题四个会话，三份通过全量验收，一次限时内未交付。Python 局部组少跑了测试，交付却晚了 50.50 秒。[会话统计](results/repair.json) · [实战源码](tests/repair.py)
- [真实提交与长期复测](HISTORY.md) · Seed 在两个项目 44 个提交上做了 54 步验证。先缓存通过结果，再只回退实现，四次都重新发现了旧故障。可查看[验证源码](tools/verify.py)、[实验脚本](tests/history.py)和[逐步数据](results/history.json)。
- [八种语言的复测对照](POLYGLOT.md) · 在八个开源项目的选定测试中，48 次修改与还原均与全量组结果一致，少跑了 66.2% 的测试组。首次记录依赖用时 72.24 秒，抵消了六步节约的 70.72 秒。可查看[逐步数据](results/poly)和[实验源码](tests/poly.py)。
- [按需读取与增量复测](QUERIES.md) · 在三个 Python 历史缺陷中，只读失败用例比整份测试文件少约 45% 的累计输入。主动查询依赖使等待时间增加。局部复测在 18 次修复和还原回放中与全量一致，减少 86.8% 的用例执行，不能等同于端到端提速。
- [诊断与函数定位](DIAGNOSTICS.md) · 对照带行号的错误、可能相关的函数和原始输出。定位给出线索，未证明根因。
- [工具输出摘录](BRIEF.md) 和 [模型自主选择](VIEWS.md) · 缓存未命中下降时，模型仍可能花更多时间查原文。
- [文件版本与测试证据](STATE.md) 和 [电梯调度压测](NIGHT.md) · 比较完整工作记录、预取、切换问题和其他策略。
- [历次实验记录](EXPERIMENTS.md) · 包含负面结果、限制和测量口径。

## 代码与复现

[运行指南](GUIDE.md) · [C 主循环](src/loop.c) · [模型请求](src/model.c) · [上下文](src/context.c) · [文件版本](src/versions.c) · [实验工具](tests/lab.c) · [测试依赖](tests/query.py)

Linux 下可先运行 `make test`。实验沙箱使用 Bubblewrap。名称含 live 的实验和 make freehand-paper 调用真实模型并消耗额度。不要把敏感文件放入实验目录。报告中的本地提交编号和 build 目录用于记录实验来源，公开库从独立快照起步，不含历史日志、密钥、第三方项目副本或本地交接文件。

## 仍待回答

当配置和外部数据变化时，如何判断已经通过的测试是否仍然有效？旧版本没走过的新分支如何触发复测？怎样把查询放在工具内部，减少模型来回请求，又能让它在需要时看到完整证据？
