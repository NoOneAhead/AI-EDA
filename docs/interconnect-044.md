# 从独立 PCB 分配点对点线束

HDI 操作 **interconnect** 读取 2 至 3 块独立布线板及物理端子，尝试为 1 至 4 条接口链路分配电缆。使用场景是 3.3 V 逻辑、独立外部供电和共地回流。当前支持 UART 加半双工方向控制、SPI 主机加数据就绪端的专用接口。没有 I²C 开漏或共享多从机电缆的实板证据。

## 入口

[独立生成请求](../examples/acceptance/interconnect.json) 可直接执行。复算时使用新目录。

~~~powershell
aieda hdi examples/acceptance/interconnect.json
python experiments/interconnect_044.py --exe path/to/aieda.exe --out build/wire-check
~~~

每块板有独立 id。design 可给出已有详细响应，或使用 bga_controller、can485_design、sensor_interface 的原生请求。嵌套生成只接受整板 route，强制读取详细证据，禁止递归、portfolio 或直接导出。generation_budget 最高 13，按三个入口最坏布局布线候选数 1、4、8 求和后预检。生成失败时返回失败板、错误或未接网和已生成的记录。端口搜索另设 budget，默认 12000，最大 100000。每条链路保留最多 256 个候选，达到搜索或存储限制时给出 search_budget。

| 字段 | 含义 |
| --- | --- |
| boards[].supply | pins 按输入正端、回流端排列，source_v 和 accepted_v 按最小、最大值排列。真实两针头和板上稳压输入需一致 |
| boards[].logic | pin 必须是稳压器输出，或经指定降压电感和反馈接回的物理输出。range_v 必须覆盖器件容差和板压降预算 |
| boards[].ports | protocol 为 uart 或 spi，role 为 controller 或 device。rate_hz 给适用下限和上限。signals 为信号到一组真实插针编号的映射 |
| links[] | 左右端 a 和 b 各声明 board、候选 ports，顺序任意。rate_hz 为 UART 比特率或 SPI 时钟频率，length_mm 为单根线长度 |
| links[].fixed | 指定必须实际出现的 [a 端针号,b 端针号] 对，禁止一针多用。其余接点继续自动选择 |

TX 始终从控制板发往收发器 D，RX 从收发器 R 返回，DIR 同时驱动 DE 和 RE_N。SPI 的 CS_N、SCLK、MOSI 由主机发送，MISO 和 DRDY 返回。两种接口均要求各自的 GND。排针角色按其连接的外部驱动定义，求解器从板内实际有源端和最多一只已知串阻核实驱动方向。GPIO 候补只允许承接方向和就绪信号。先查 MCU AF 及器件原始引脚，再枚举候选和固定接点组合。全局回溯保留已经使用的端口、整个壳体和信号网，允许各壳体用各自明确的地触点。依次最小化悬而未决的电气项、时钟变更数和壳体数量。

**wiring_ok** 仅说明存在一一对应的物理接线。board 和 routes 经原生冷验，BOM、网络、NC、焊盘、方向和稳压器逐端核对。完整导入的旧响应仍带 upstream_unreplayed，缺原始请求时不将其原有 ok 当独立证明。上游筛查失败或供电风险使 ok 为 false，保留可复查的电线和 holds。detail=true 输出每个孔位、未装触点、壳体三角记号对应的板端 1 脚及板坐标、导线、电平和时钟。供电端不可占用为信号，线束没有专门供电导线，跨电源上拉、回灌和上电次序仍需另审。

## 证据和局限

[器件及电气依据](../library/harness/parts.json) 固定板端 Samtec TSM、线端 Harwin M20-106 系列和 M20-1180042、Alpha Wire 3050 24 AWG。方针标称 635 µm，线端规格 640 µm。跨厂尺寸只作候选筛查。非防呆插接、触点电阻和载流条件、压接可靠性及实物配合均未验证。导线电阻按 20°C 标称 Ω/kft 乘长度 mm 除以 304800。信号静态试算取外部上拉、下拉和接收漏电之和，逐端计入串阻和回流线上的降压，另查高低电平门限、驱动测试电流和供电边界。不含连接器触点、信号动态电流、内置拉阻变化、公共地漂移、SI、EMC 或启动状态。输入电平超出表征范围只能说明证据不足，不能据此断言实物损坏。

隔离复算使用三份生成器、两条 100 mm 线束，共有 10 根线、20 个触点和 6 个线端壳体。两端倒置、固定 SPI2 和 GPIO 占用回溯均复算。主机原 20 MHz 与外设速度冲突，只有 allow_prescaler 明确为真时才允许另提分频。实例按独立 ADC 排程 1.25 MHz，主机 80 MHz 除以 64。HSI ±4% 传播至 PLL 仅作敏感度。1.20…1.30 MHz 下最小半周期余量 344.615 ns，采集时隙余量 3141.981 µs，不含板间传播和主机响应。未生成控制软件。

最小高电平余量 55.338 mV、低电平余量 285.379 mV，但 8 条信号的独立供电交叉角超出适用电压界限 165 或 198 mV。收发器板原热筛查失败，替换降压器的 90% 效率假设也不能消除未验证条件。原始套件保留 electrical_hold。23 个反例覆盖电源颠倒、同针复用、空地端、串口与时钟超限、错误网表、伪造板键、断路和超预算等。定向单元测试和实验脚本不包含实物证据。
