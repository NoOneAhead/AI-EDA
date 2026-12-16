# M06 外部晶体配套核验

## 结论

保留独立的 8 MHz 无源基频晶体。0.58 冷包的 F072、ABM7 与两颗负载电容均未改动，额定等电容近似的启动比约为 15.8314。未证明任一新配对覆盖实际板级启动、稳态耗散、全温频差与完整接口。M06 和 M07 继续按原始回执复算。以下为原厂文件复核及离线算例，未询价、采购、配置、设计落板或上机。

现有 [ST DS9826 表 39](https://www.st.com/resource/en/datasheet/stm32f072c8.pdf#page=68) 的 10 mS 下界对应启动跨导。按 [AN2867 第 13–16 页](https://www.st.com/resource/en/application_note/an2867-guidelines-for-oscillator-design-on-stm8afals-and-stm32-mcusmpus-stmicroelectronics.pdf#page=13) 的额定负载、对称电容筛查可计算比值。不能由此推出振荡时两端峰峰值或大信号增益。历史样机和别家 MCU 的相同频点不可移植。频率、负载、启动增益、功耗需要绑定同一设计与同一条件。现有 `src/hdi/clock/proof.rs` 只接纳受审的已装工况证据，`admission.rs` 对负载只验证正值，物料额定及负载偏差适用性必须在来源审查中核对。`library/timing/fitted_clock.json` 当前未登记这样的区间。

## 外置晶体驱动候选

[TI CDCE913PW，SCAS849I，第 3–6、19–20、25–27 页](https://www.ti.com/lit/ds/symlink/cdce913.pdf) 使用独立的 Xin 1 脚、Xout 14 脚接石英晶体，Y1 11 脚作为单路时钟，候选接到 F072 的 OSC_IN 并释放 OSC_OUT。表 9-3 和 9-4 的出厂设置选择晶体，Y1 经 PLL1 多路选择器，MUX1 旁路 PLL、Pdiv1=1。使能 S0 需遵守 1.9 V 上限，不能直连 3.3 V。VCtrl 在不用时悬空。供电需增设 1.7–1.9 V 内核电源，VDDOUT 两脚可使用 2.3–3.6 V，外部 15 pF 以内负载和串行配置引脚仍须逐项复验。图例中的 27 MHz 不能当成 8 MHz 的时序认证。

原厂推荐基频 8–32 MHz、ESR ≤100 Ω。XCSEL 出厂 0Ah 档名义 10 pF，按表 9-3 脚注 8 另计 1.5 pF，故名义余量为 CL−11.5 pF。实际容差及 PCB、焊盘、端子附加负载需另证。表中功率采用 [单模周期模型](xtal-boundary-057.md) 的高电抗根，对两端分别假设 1.9 Vpp，在额定 CL 及给定正偏压力计算。1.9 V 供电上限不能当作引脚摆幅保证。

| 晶体 | ESR 裕量 Ω | 剩余有效负载 pF | 等峰峰值压力下 µW | 许可耗散 µW | 对称充分上限 Vpp |
|---|---:|---:|---:|---:|---:|
| [ABM7-8.000MHZ-D2Y-T](https://abracon.com/Resonators/ABM7.pdf) | 0 | 6.5 | 497.4443 | 100 | 0.8518858 |
| [H130B-8.000-12-2030-EXT-TR](https://www.raltron.com/webproducts/specs/CRYSTAL/H130B-8.000-12-2030-EXT-TR.pdf) | 0 | 0.5 | 227.9188 | 300 | 2.1798377 |
| [Würth 830029914 Rev19](https://www.we-online.com/components/products/datasheet/830029914.pdf#page=2) | 60 | 4.5 | 165.9806 | 500 | 3.2976909 |
| [Würth 830106162701 Rev11](https://www.we-online.com/components/products/datasheet/830106162701.pdf#page=2) | −50 | 4.5 | 641.7344 | 100 | 0.7500253 |

上界超过额定仅说明该模型未完成充分证明。H130B 的 1.9 Vpp 单模压力按 0.001 pF 格点在 14.480 pF 仍覆盖功率，不能把失配后的可达频率视作已知。830029914 的 ±5 ppm 年老化仅为 25 °C 典型值，其 ±85 ppm 总和限于灵敏度算例。四款在负偏工况都会略低于名义 8 MHz，需确认厂商最低频点对瞬时频率的适用性。

TI 的启动示例为 27 MHz、8 pF，45–55% 占空限值对应 100 MHz VCO。均未给出本 8 MHz 旁路工况保证。[F072 DS9826 表 37 和 45](https://www.st.com/resource/en/datasheet/stm32f072c8.pdf#page=66) 的输入电平、15 ns 最短脉宽、20 ns 最大边沿与 PLL 40–60% 占空要求仍须满足。未找到 CDCE913 本工况的负阻或启动增益下界、直达晶体功率上界、全程摆幅、装板频率、旁路时序与电源顺序完整证据。

[TI CDCE706，SCAS815I 图 13 与分频默认值](https://www.ti.com/lit/ds/symlink/cdce706.pdf#page=16) 也支持晶体输入，但若采用其出厂 PLL 路径，8 MHz 分别乘 8/1、250/27、3136/375 得 64、74.0741、66.9013 MHz，全部低于普通模式 80 MHz 下界，更不在上电高速范围。这个排除仅适用于出厂 PLL 路径，其他定制、旁路配置未验证。

## MCU 配套

[Microchip SAM E70/S70，表 58-23](https://onlinedocs.microchip.com/oxy/GUID-174CB4CE-C435-49E8-BF01-3B8ABC11F056-en-US-8/GUID-3CCDFA6E-729B-496A-A173-EA366CCAE908_2.html) 对 8 MHz 基频明确给出 ESR ≤140 Ω、动容 1.6–8 fF、并容 ≤7 pF、额定 CL 12.5–17.5 pF、驱动 30 µW 上限。[表 58-22](https://onlinedocs.microchip.com/oxy/GUID-174CB4CE-C435-49E8-BF01-3B8ABC11F056-en-US-8/GUID-CCF05A28-8F60-45D5-9675-CAC51825EA35_2.html) 的内置等效负载为 7.5–10.5 pF，启动时间限值分列 3、12、20 MHz，不能插值成 8 MHz 保证。[选型说明](https://onlinedocs.microchip.com/oxy/GUID-174CB4CE-C435-49E8-BF01-3B8ABC11F056-en-US-8/GUID-82488C7E-A8D3-44CA-BF59-BB7698CEB075_2.html) 强调真实负载必须计入芯片及板级寄生。原厂另提供[家族数据手册](https://ww1.microchip.com/downloads/aemDocuments/documents/MCU32/ProductDocuments/DataSheets/SAM-E70-S70-V70-V71-Family-Data-Sheet-DS60001527.pdf#page=1866)，本轮参数按原厂分节网页读取。

830029914 的 16 pF、40 Ω、7 pF、500 µW、−40 至 85 °C 可与相应栏逐项核对，若其余条件成立，驱动上限有 470 µW 余量。每侧外电容需为 11–17 pF 减去两倍等效板级寄生，含义是内置负载变化导致匹配值变动。固定同一电容能否覆盖全角点仍未知。该晶体未给动容边界，且 MCU 增益下界未证。830106162701 的 150 Ω 超限，另两款额定 CL 越界。SAM 的 [GPNVM1 启动选择](https://onlinedocs.microchip.com/oxy/GUID-174CB4CE-C435-49E8-BF01-3B8ABC11F056-en-US-8/GUID-26DEAE60-E33F-4A69-8827-42C362C8C6FC.html) 和 [ERASE 功能](https://onlinedocs.microchip.com/oxy/GUID-174CB4CE-C435-49E8-BF01-3B8ABC11F056-en-US-8/GUID-B4538C69-39FC-4537-903A-07D2004586E4.html) 涉及非易失位与擦除，不能直接承接原先的硬件 BOOT 开关。该系列未形成完整替代设计。

[NXP MCXA153，表 23–25](https://www.nxp.com/docs/en/data-sheet/MCXAP64M96FS3-DS.pdf#page=29) 将 8 MHz、100 Ω、5 pF、18 pF、8 fF、49.47 mH 组合列为 24–34 µW、启动典型 1240 µs。表注标出启动和电流基于仿真。相邻表 24 的通用栏仅 2 pF、50 Ω，不能套到这行。实装 ABM7 的 7 pF 并容上界和缺少动态参数使该行无法移植。[AN14798 第 8–9 页](https://www.nxp.com/docs/en/application-note/AN14798.pdf#page=8) 的选型实例又是 16 MHz。

[NDK EXC17B-00168](https://www.ndk.com/en/products/upload/circuit/search/EXC17B-00168.pdf) 给出 8 MHz 无源晶体 NX5032GA 与 Renesas RX671 的真实配对试验，3.3 V、各 7 pF、8210 Ω 负阻幅值、110 µW、2 ms。原厂明确限定评估板参考且 [RX671 调试接口](https://www.renesas.com/en/document/mat/rx671-group-capacitive-touch-evaluation-system-users-manual#page=18) 未证明提供题面需要的 SWD，故不转用。

## 离线复核

```powershell
$p = 'output/v0.58.0/project58/cold/initial/package'
$h = 'eadc427243572b709357873d0afee3127aaa7b24e1399ba2212e51424b4aab39'
python -B experiments/clock_match_059.py --package $p --expect-receipt $h
```

该脚本复用现有包绑定与周期功率界，候选表为原厂资料的人工摘录，无供应商原文自动校验。基础反例验证 CL、ESR、驱动超限、未给摆幅不计保证和出厂 PLL 范围。脚本不替换实装物料或改变任何验收状态。
