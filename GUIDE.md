# Seed Agent C

Linux 上的 C17 命令行 Agent。在线模式通过兼容 Chat Completions 的 HTTPS 接口调用模型。模型可直接回答，也可以先读取调用者指定的文件，再根据工具结果回答。支持单次提问和同一进程内的连续对话。

## 快速启动

在 Windows 桌面双击 `Seed-Agent-C.cmd`，看到「你 ›」后输入问题并按回车。入口会在专用 WSL2 中运行 `make -s seed`，按需编译工作区的最新代码，再进入 `./seed chat`。启动本身不调用模型。重开窗口即可使用后续更新。

- 直接追问会带上之前成功的对话和工具结果。失败的回合会丢弃。输入 `/new` 清空本地上下文，输入 `/exit` 退出。本程序不把对话写入磁盘。
- 桌面默认不提供本地文件。若希望它阅读指定文件，可在项目目录运行 `./seed chat src/loop.c src/loop.h`。指定的文件在本进程中始终可用，包括执行 `/new` 后。
- Windows 启动脚本保存在 `tools/Seed-Agent-C.cmd`。它面向 Seed-Agent-C 发行版，默认项目目录为 `~/seed-agent-c`，可用 `SEED_PROJECT` 覆盖。

## 在专用 WSL 里使用

项目目录为 `~/seed-agent-c`。Ubuntu 需要 Make、Clang 或 GCC、OpenSSL 开发文件和系统 CA 证书。首次构建可安装 `build-essential clang libssl-dev ca-certificates`。

```sh
make
./seed ask '简单解释一下文件描述符。'
./seed -n 2 ask '读取这两个文件，概括主循环如何限制工具调用次数。' src/loop.h src/loop.c
```

`ask` 和 `chat` 发送问题时都会消耗模型额度。问题和命令行中列出的文件路径会发送到所配置的服务。模型实际请求时才读取对应文件，将完整内容或错误作为工具结果发送。未列出文件时不提供读取工具。不要列出私密文件，不要在命令行写密钥。模型回答未经过事实核验。

`-n` 在模式名之前设置工具调用上限，默认 8。每轮模型请求最多为工具上限加一，单次用量按服务返回的 `usage.total_tokens` 显示。该上限不控制金额或每次生成的长度。不做自动重试。标准输出只写最终回答，进度和错误走标准错误。

## 配置与轮换

在可信的 WSL 终端运行 `bash tools/configure`，依次输入 HTTPS Base URL、模型 ID、密钥。工具隐藏密钥输入。已有配置时，前两项按回车可保留，第三项输入新密钥。此操作只更新本地文件，服务端旧密钥需另行撤销。

配置默认存放在 `~/.config/seed/profile`，三个字段各占一行，明文保存在当前用户私有文件中，权限 600。可用 `SEED_PROFILE` 指向其他私有配置文件。不要放在仓库中。支持包含端口和路径前缀的 HTTPS 地址，程序追加 `/chat/completions`，不跟随跳转。

## 验证

```sh
make test
make -B test CC=gcc
make -B test CFLAGS='-std=c17 -g -O1 -fsanitize=address,undefined -fno-omit-frame-pointer'
make -B
```

以上测试均离线，使用模拟返回值和临时数据，不读取真实模型配置。执行 `make test-live` 会使用个人配置和模型额度，生成随机样本并核对返回值，最多两次请求。模型输出若多出其他文字，严格比对也会失败。

## 手动调试

```sh
./seed manual '这个项目叫什么？'
printf 'read Makefile\\ncite 1 2\\n' | ./seed -n 2 manual '查看默认编译器和编译选项'
```

手动模式不调用模型。输入 `read 路径` 后可用 `cite 起行 末行` 引用最后一次读取的原文，行号从 1 开始。输入 `answer 文字` 返回指定文字，输入 `fail 原因` 以失败结束。文件内容会显示在标准错误中。

## 交接

- `src/loop.c` 处理决策、工具回传及次数上限。`src/main.c` 提供命令行、手动决策和只读工具。`src/model.c` 管理会话及同轮多个工具调用，按 ID 回传结果，保留原始 assistant 消息。
- `src/json.c` 和 `src/http.c` 自行实现所需 JSON 和 HTTP/1.1 功能。TLS 由 OpenSSL 处理，校验证书链和主机名。当前只支持非流式返回。响应小于 2 MiB，会话历史最多 4 MiB。单次读取上限 64 KiB，限普通文本文件，不跟随末级符号链接，拒绝 NUL 和 ESC。
- 已验证桌面入口的中文多轮追问、重开对话和退出，以及反代单文件真实调用与随机值核对，同轮多工具回传也已在独立编程实验中验证。桌面入口依旧只读。暂未实现跨进程记忆或完整权限系统。
- Windows 上可复制 `tools/seed.ps1` 到当前目录，在 PowerShell 7.3 及以上运行 `.\\seed.ps1 'make test'`。默认进入 WSL2 的 Seed-Agent-C 和 `~/seed-agent-c`，可用 `-Distribution` 和 `-Project` 覆盖，后者使用 Linux 绝对路径。不传命令打开 Bash。

## 上下文实验

默认 `SEED_CONTEXT=linear` 保留所有成功历史。`reset` 在已完成的工具记录累计达到 `SEED_RECENT_BYTES` 后，将先前每轮收缩到用户问题与最终回答。`evidence` 额外比较同一路径的成功读取结果，若内容改变，向模型撤回直接依赖旧内容的整轮工具记录和回答。读取失败不证明文件改变。默认阈值为 32768 字节，实验可以覆盖。当前轮不会拆开工具调用链。完整历史仍在进程内，4 MiB 保护上限仍然适用。

`SEED_METRICS=1` 向标准错误写入每次请求和工具结果的 JSON 事件。字段包括 API 耗时、历史原始和可见字节、命中和未命中 Token、工具成功状态和返回长度。服务端未提供的用量记为 null。正常调试和错误消息也可能出现在标准错误中。详见 [实验记录](EXPERIMENTS.md)。

## 独立编程实验

`make test-lab` 离线检查临时工作区隔离及参考判定，需要 Linux、GCC、Bash、Bubblewrap、util-linux 和可用的用户命名空间。依赖不可用时直接停止。普通桌面和 `seed ask` 不开放命令执行。实验程序在全新的临时目录中通过 read_file 和 run_command 搜索、修改、编译和测试合成 C 项目。不同指令共享 /work 中的文件，进程环境与 /tmp 不共享。

以下两个目标会消耗真实模型额度。运行前确认使用的是实验账号。

- `make compare-live` 运行三种上下文策略的正反序文件更新测试。
- `make coding-live` 分别从同一份错误程序出发，完成修复和需求变更。可通过 `SEED_CASE_SEED` 指定判定种子，可通过 `SEED_RECENT_BYTES` 调整阈值。输出位于启动时打印的 build 子目录。查看 summary.tsv 时，answers 每位 1 表示对应检查通过，0 表示失败。withdrawn 和 compact 反映最后一个请求的历史视图。

两个实验只用合成材料。不要把真实仓储题的参考实现、隐藏输入或历史提交挂载进选手环境。命令执行环境是本地测试辅助设施，不作为通用的不可信代码托管服务。

### 仓储三阶段实验

在 WSL 项目根执行 `make -s -j3 test test-lab`。仅当缺少公开包时运行 `python3 tests/warehouse-fetch.py`。下列命令会同时启动全记录组和笔记组，消耗两组真实模型额度。两组分别从公开原版开始。报告位于启动时打印的目录，保存实际设置和程序 SHA-256。不要清理 build 下的实验数据。

```bash
make warehouse-pair-live
```

每组内部依次进行优化、兼容性对拍和交接。两组均写笔记，只有 notebook 在模型报告 SOLVED 且独立重编译通过 5 项公开检查后，才从后续请求收起这一阶段的工具往返。依然保留原问题与回答。通过公开检查不保证笔记或所有输入都正确。桌面端保持原样。

|仓储实验环境变量|默认值|用途|
|---|---:|---|
|SEED_BENCH_JOBS|5|每组同时核对的公开样例数，范围 1–5。1 使用原版串行 bench.py|
|SEED_LAB_WARN|24|每阶段建议调用次数，达到后在该批结束提醒一次，0 关闭提醒|
|SEED_LAB_LIMIT|0|每阶段硬上限，0 不限次。设为正数时，最后一次结果回传后停用工具并请求据实总结|
|SEED_LAB_TIMEOUT|2700|整场墙钟秒数，含三个阶段和独立验证|
|SEED_HTTP_TIMEOUT|240|单次请求网络等待期限（秒），不自动重试|
|SEED_TOOL_TIMEOUT|240|一次隔离命令或独立验证的墙钟秒数|
|SEED_TOOL_CPU|120|隔离环境单个进程的 CPU 秒上限|

时间使用正整数，所有设置最多六位十进制数，无前导零。可在启动前按需覆盖，例如 `SEED_LAB_WARN=32 SEED_LAB_LIMIT=60 SEED_LAB_TIMEOUT=2400 bash tests/warehouse.sh notebook`。提醒线达到或超过硬上限时以硬上限为准。次数和时间都不能精确限制费用。原始历史仍受 4 MiB 限制。

正常异常退出或整场超时时，报告的 `partial/` 保存源码、笔记和已有的待验回答，`interrupted` 标记所在阶段。断电、强杀或磁盘写入失败可能来不及保存。中途快照只供诊断，不能还原模型会话。每个完成阶段单独留存 `src-N/`、公开测试和 `stages`。使用 `make test-lab` 可离线检查隔离、超时和异常保存。


只跑一组可用 `bash tests/warehouse.sh linear`（全记录）或 `bash tests/warehouse.sh notebook`（笔记）。快速检查复用公开 measure.py 的编译、执行和摘要核对，五组均须通过。并行时 CPU 秒数只供参考。复测新种子可用 `bash tests/warehouse-recheck.sh 714206 全记录报告目录 笔记报告目录`，只使用本地公开包和两份最终源码，不调用模型。先并行生成输入、检查合法性并计算基线，再在两个独立环境中同时核对最终源码。报告的 A、B 对应传入的第一、第二个目录。

日常实验默认两组并行。仅需精确计时时单独运行对应检查，避免同时跑其他负载。新版报告用 `verify-ms` 记录每阶段独立复测的墙钟毫秒，日志 `tool_time` 给出紧随其后的单次工具调用耗时（微秒）。模型耗时单独见 `summary.tsv` 的 seconds 列。并发会影响共享缓存、可用算力和服务端限流，不能将并行计时解释为程序的纯性能差异。

### 保留最新版（latest，仅实验版）

运行 `make -s -j4 test test-lab` 做离线回放和隔离测试。运行 `make versions-live` 会消耗真实模型额度，同时进行全记录、立即清理、延迟清理三组小型 C 任务，报告在 build/versions-*。默认判定种子 15740。单组可运行 `SEED_RECENT_BYTES=4096 bash tests/coding.sh latest`。仓储入口支持 `bash tests/warehouse.sh latest`，尚未用这个选项做长任务验证。桌面端默认策略保持不变。

在首次提问、后续阶段开始和每条命令结束时，实验程序在隔离环境中读取清单里的文件，按 SHA-256 对比。首次仅建索引，之后把变化的文件全文或缺失标记附在更新处。请只列出可以发送给模型的实验文本。清单外文件不自动追踪，单文件最多 65472 字节，快照失败则本场停止。每次都要重新核对文件，有额外本地开销。

相同路径只保留最新的文件读取或快照。文件变化立即提醒旧结论待复验，累计被替代的内容达到 SEED_RECENT_BYTES（默认 4096 字节）或进入下一阶段时用占位符收起。阈值 1 表示立即清理。保留用户要求、工具调用配对和未修改文件的最新内容。任一清单文件变化都使先前的命令和输出被标记为旧记录。命令内部的多步读写、自然语言和笔记里的旧代码没有细分。指标 stale 和 compacted 在此模式分别统计过期、已隐藏的内容片段数。原始消息仍有 4 MiB 上限，实验进程遇到请求失败即结束。

### 多策略筛选与电梯模拟

桌面仍默认全记录。新增三种实验策略。差分（delta）核对真实文件，模型看过对应版本时，按公共行前后缀追加一段替换说明，最多连续三次，然后重新发送全文。未见原文、相同部分不足 101 字节或标记冲突时也发全文。原始记录不会因此缩短。分层（tiered）保留最近一个已完成工具回合的详情和全部问答。按问题切换（focus）使用实验驱动在每轮前给出的 `@focus 编号`，显示同一问题的工具记录和所有问答。切回时仍要核对文件是否改变。预取、可执行回归、分支均只在 Python 试验脚本内。

在项目根运行，需 Python 3、GNU coreutils、GCC、Bubblewrap 和原有构建环境。C 任务独立检查器先做正反例自测。电梯依赖的公开文件由固定版本与 SHA-256 清单校验。

~~~bash
make -s -j3 test test-lab trials-offline
python3 -B tests/elevator-fetch.py
make -s elevator-offline
# 以下两项会调用真实模型，各自并行
make -s trials-live
make -s elevator-live
# 用实际打印出的目录替换 REPORT，不调用模型
python3 -B tests/elevator.py check REPORT
python3 -B tests/elevator.py regression REPORT/linear/v3.py
~~~

最后一条是针对 mixed 983711 的专项回归。退出 1 可表示退步，核对输出和错误信息。可用 `SEED_CASE_SEED=48017 python3 -B tests/trials.py tree linear prefetch focus delta` 复测指定组，会消耗额度。实验默认不设硬调用上限，短任务每进程限时 360 秒、电梯 1500 秒，分别每阶段 8、15 次提醒。可设置 SEED_LAB_LIMIT 和 SEED_HTTP_TIMEOUT。模型仅在隔离的临时目录运行。电梯实验只接收单文件控制器，快照上限 65472 字节。工具输出、模型写的代码和实验报告均留在本机 build 目录，切勿在宿主环境直接运行候选。

### 最后一轮追加状态实验

仅实验程序支持 SEED_CONTEXT=state。问题、工具协议和过去发出的消息通常保持原样，文件变更后追加当前全文和相关测试需复验的提醒。每次构造请求时，若可见历史达到 SEED_RECENT_BYTES（默认 3145728），仅归档已过期且能节省字节的内容，保留角色与调用 ID。原始历史仍有 4 MiB 硬限制，阈值按字节计，不感知模型 Token 上限。任意命令的依赖仍保守处理。阶段间的精确测试依赖和预取由 Python 实验脚本实现。

~~~bash
make -s -j3 state-offline test test-lab trials-offline
# 下面两个 live 入口会消耗真实模型额度。分开运行，根据短任务结果决定是否扩大。
make -s state-live
python3 -B tests/state.py audit SHORT_REPORT
python3 -B tests/elevator-fetch.py
python3 -B tests/state_elevator.py live
python3 -B tests/state_elevator.py check ELEVATOR_REPORT
~~~

SHORT_REPORT 和 ELEVATOR_REPORT 分别替换成两次 live 打印的目录。audit 在全新环境重测所有阶段，check 只在尚未评测的目录运行，均不调用模型。短任务最多六路，电梯两组并行，独立模拟最多四路。总时限按每个会话计算，SEED_TRIAL_SECONDS 默认 360，SEED_ELEVATOR_SECONDS 默认 1500。SEED_HTTP_TIMEOUT 默认 180 秒。SEED_LAB_LIMIT 默认 0 表示不设硬次数上限，短任务每阶段 8 次、电梯 12 次仅提醒。工具事件记录清单序号及命令特征，避免记录命令内容。实验方法与局限见 [追加状态报告](STATE.md)。

### 命令输出摘录

仅实验版 seed-lab 支持 SEED_LAB_BRIEF。默认 0 关闭，启用时取 2048 至 65472 字节。超过阈值时先存入本场 notes 目录，再向模型返回摘录、行号、退出码和 /journal/output-N.txt 路径。实验驱动需要预先建立独立的 notes 目录。命令显式包含 /journal/ 时按旧上限返回，建议用 grep 或 sed 按需查询。命令原始文本最多存 1 MiB，超限会标明截断，专用文件读取保持原有行为。日志可包含命令输出的全部内容，只在隔离的公开或合成任务中使用。

- make -s brief-offline 使用模拟模型、真实沙箱和独立正反例，无需私有配置。
- make -s brief-live 会消耗真实模型额度。三种场景各比较原样和摘录，最多四路并行，摘录组默认 2048 字节。可设 SEED_TRIAL_SECONDS、SEED_LAB_LIMIT、SEED_HTTP_TIMEOUT。参见 [实验结果](BRIEF.md)。

### 自选工具输出与 BugsInPy

仅实验版开启 SEED_LAB_VIEWS=1 并设置有效的 SEED_LAB_BRIEF 时，run_command 接受可选参数 view。full 返回原文，failures 从 unittest 首个失败分隔行开始返回，未找到时返回末尾 12 行并提示。tail 返回末尾 12 行，status 仅返回状态及日志元数据。省略时沿用自动摘录。显式 /journal/ 查询按原有规则直接返回。单次回复约 64 KiB 上限，捕获至多 1 MiB。

- make -s bugs-check 下载并核对三套指定的公开输入，复现历史缺陷并离线核对失败详情。首次需要联网，不调用模型。
- make -s bugs-live 在验证原始失败后并行运行三题三组，会消耗模型额度。采用原有 SEED_TRIAL_SECONDS、SEED_HTTP_TIMEOUT 和 SEED_LAB_LIMIT。测试版本与摘要固定在 tests/bugs.py，报告见 [自选工具输出](VIEWS.md)。

### 诊断定位和结果复用

make -s diagnostics-offline 复现同一批历史缺陷并验证关联函数定位、重复诊断和源码变化。首次缺少公开输入时联网校验下载，无需模型。make -s diagnostics-live 会调用真实模型，三题三组并行，沿用 SEED_TRIAL_SECONDS、SEED_HTTP_TIMEOUT、SEED_LAB_LIMIT。每次重新运行测试，独立验收仍走原版 unittest。仅实验沙箱的 /task/check.py 支持 --full 重新运行并展示普通全文，诊断模式加 --follow 可展开一层同模块直接调用。见 [诊断实验](DIAGNOSTICS.md)。

### 按需读取和增量复测

make -s queries-offline 复现三个上游缺陷并检查依赖记录，缺少公开输入时联网下载，不调用模型。make -s queries-live 调用真实模型，三题三组最多六路并行。沿用 SEED_TRIAL_SECONDS、SEED_HTTP_TIMEOUT 和 SEED_LAB_LIMIT。每组先诊断再修复，最终独立跑完整 test_utils。用 python3 -B tests/query_trials.py audit REPORT 对 live 打印的报告目录做双向离线回放，不调用模型。tests/query.py 只在实验沙箱内执行，局部结果不能替代全量验收。详见 [按需读取实验](QUERIES.md)。
