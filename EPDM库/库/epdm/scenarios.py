# -*- coding: utf-8 -*-
"""典型应用场景的选型"目标画像"。

这里的数值是**工程起点假设**，不是文献证明的最优值：
它代表"如果我要做这类产品，会先去库里找什么结构区间的基料"。
用完后必须用实测数据把假设替换掉。
"""
from __future__ import annotations

SCENARIOS = [
    dict(
        name="高压直流电缆附件绝缘（低电导方向）",
        ethylene=66.0, diene=4.5, mooney=55.0, oil=0.0, diene_type="ENB",
        apps=["电缆", "绝缘", "附件", "cable"],
        weights={"diene": 1.4, "ethylene": 1.1, "oil": 0.8, "application": 1.0},
        why="直流下空间电荷与电导主导，倾向中等偏高的乙烯（保证尺寸稳定）、"
            "中等 ENB（保证可硫化又不过多残余双键）、非充油（减少未知油品变量）。",
    ),
    dict(
        name="中压交流电缆绝缘/护套",
        ethylene=62.0, diene=4.5, mooney=55.0, oil=None, diene_type="ENB",
        apps=["电缆", "绝缘", "cable"],
        weights={"diene": 1.2, "application": 1.0},
        why="交流下介损与耐热为主，工艺性权重更高；充油与否可按硬度需求选。",
    ),
    dict(
        name="通用模压/密封制品",
        ethylene=58.0, diene=5.5, mooney=55.0, oil=None, diene_type="ENB",
        apps=["模压", "密封", "制品"],
        weights={"mooney": 1.0},
        why="要求流动性与压缩永久变形平衡，中乙烯、中高 ENB 是常规选择。",
    ),
    dict(
        name="低温柔性制品（胶管/胶带）",
        ethylene=52.0, diene=4.5, mooney=45.0, oil=None, diene_type="ENB",
        apps=["胶管", "低温", "柔性"],
        weights={"ethylene": 1.3},
        why="低乙烯降低结晶倾向，Tg 与低温脆化表现更好；门尼偏低便于低温成型。",
    ),
    dict(
        name="高硬度/高填充胶料",
        ethylene=70.0, diene=5.0, mooney=70.0, oil=None, diene_type="ENB",
        apps=["高硬度", "填充"],
        weights={"mooney": 1.2, "ethylene": 1.2},
        why="高乙烯提供生胶强度，高门尼承受高填充；注意混炼生热与焦烧。",
    ),
]
