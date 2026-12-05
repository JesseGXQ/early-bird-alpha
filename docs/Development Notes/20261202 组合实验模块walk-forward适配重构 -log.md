walk-forward 需要组合实验模块所需调整：

-[x] DiagnosticPortfolioSpec 支持 start, end
- 权重机支持从非0权重开始【这里有必要吗？】
-[x] RiskManager 提前合并收益率数据。

- [x]会额外影响 robustness.py，那里调用了 build_global_timeline。

-[] 去检查现有状态是否已经能支持 walk-forward？

-[] walk-forward 运行后，拼接 result.target_weights，但好像权重序列有断裂：dataset.main_panel 在2008年末是 2008-12-30, 2008-12-31, 2009-01-05, 2009-01-06，但 weights 拼接后只有 2008-12-30, 2009-01-05，漏了2008-12-31，为什么？
    - 原因是 DiagnosticPortfolioExperimentRunner.run() 方法，其中实验期生成权重是：
```python
# 实验期
for i, timestamp in enumerate(experiment_timeline[:-1]):
    ...

```
也就是说，这里仅对实验时间轴的第一期到倒数第2期做生成权重，最后一期是直接放弃的，因为最后一期生成的权重，无下一期收益对应，所以这里没有计算。但对于 walk-forward 而言，某一个 fold 的最后一期权重需要生成（**是吗？**），其可以对应下一个 fold 的首个时期的收益。

- 这里一个比较干净的处理方式是：在计算 `rebalance_flags`时，把2008-12-31 日也带进去。然后在执行 walk-forward 时，我们找出fold $j$ 的测试集的最后一个调仓日$T_{j}$，然后让下一个调仓日，即 fold $j+1$ 的 `anchor` 等于 $T_{j} + h_{j}$，其中 $h_{j}$ 是 fold $j$ 的调仓周期。随后对于 fold $j+1$，其下一个调仓日是 $T_j + h_j + h_{j+1}$。

    -[x] 先写独立的 `run_weight` 方法，然后再接入到 `run` 方法中。
 
## 设计、编写和修改测试

设计：
-[x] 12/5 上午，理解 DS 对测试和源码的修改。
-[x] 12/5 上午 针对修改，编写新的测试。

编写：
交给AI。

