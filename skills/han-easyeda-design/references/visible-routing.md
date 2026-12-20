# 录屏时的 PCB 布线视图

配合[录制窗口核对](cli-preflight.md)使用。只在需要简洁的录屏画面时隐藏飞线。保留后台飞线计算，按明确指定的网名改色。录屏前先确认待布区域在实际取景框内。

## 布线前

1. 用定向 CLI 核对活动项目、PCB、窗口和未保存修改。取得 `ids={project:项目UUID, pcb:PCB文档UUID}`，不要从当前标签猜目标。已有的 X 先记录涉及网络、位置与检查结果，排除真实冲突。需要复位旧标记时，官方提供“设计 → 清除错误”，这会清空检查结果，先留存证据。[检查 DRC](https://prodocs.lceda.cn/cn/pcb/design-check-drc/)
2. 每次调用都在目标会话载入 [routing-view.js](../scripts/cli/routing-view.js)，拼接下列相应代码。第一步只读，把返回值完整另存为 JSON，后续作为 `plan` 传入。只隐藏飞线就省略第三个参数。下例两条网名和 RGB 仅用于演示。

```js
return await routingView(eda,ids,{colors:{VBAT:[255,150,25],VDD:[47,222,162]}});
```

3. 读入刚才的 `plan` 后单独调用，检查回执 `layerStatus===2`、`calculating==="active"`、`totalBefore===totalAfter` 和 `colors`。用实际截图确认飞线已隐藏、铜层仍可见、电源线和信号线容易分辨。改网络颜色可能影响工程保存状态，工具不自动保存、切页或控制 OBS。

```js
return await routingView(eda,ids,{apply:plan});
```

专业版 4.1.128 样例中，`57` 对应 `Ratline Layer`，从显示 `1` 改到隐藏 `2` 后仍有 194 条飞线。颜色读回的 `alpha` 为 255 时清晰，填 1 时几乎看不见。先核对本机接口与画面。层身份或枚举不符就停止该辅助操作，按本机版本核对[飞线显示](https://prodocs.lceda.cn/cn/pcb/view-ratline/)和[网络颜色](https://prodocs.lceda.cn/cn/pcb/route-single-routing/)。不改信号网络、图元、规则及铜层显示来换取视觉效果。

## 分批布线与检查

- 先核实际焊盘、规则、禁布和回流，再分功能区落线。每批读回走线、过孔、间距及剩余连接。通过 `await routingView(eda,ids)` 查看当前 `total` 和显示状态。切页或重开后先复核画面再继续，保留最早的原状回执。
- 未完成时不要主动触发整板 DRC 或直接调用会运行 DRC 的 `exportBoard`。实时 DRC 仍可能标出新冲突，先修正并复查。工具不会屏蔽实时警告，也不能保证画布永无 X。
- 实际走线、铺铜重建及连通性检查都完成后，将 `complete` 设为布尔真。以下调用只在确认完成且剩余飞线为零时执行传入的检查。返回 `deferred` 表示尚未运行，`reviewed` 仅表示调用已返回，仍需检查 `result` 的状态、违规数、失败项和规则组。录屏结束时若仍有断路，也要在录屏外执行完整电气检查并报告遗留项。

```js
return await reviewRoutedView(eda,ids,complete,() =>
  eda.pcb_Drc.checkDetailed({includeGroups:true}));
```

## 恢复和异常

录屏结束后按用户要求保留或恢复显示。需要恢复时仍传入最初的 `plan`。脚本只恢复指定网络的原 RGBA 或空色 `null`，并恢复飞线层原本的显示状态。工程或文档变化、网名缺失、有第三种颜色、飞线计算停用等情况会报错。客户端拒绝空色时必须核对原始回执并检查画面，不能声称已经恢复。

```js
return await routingView(eda,ids,{restore:plan});
```

调用失败时可能已经修改部分显示。先重新只读核对当前状态与最初回执，排除用户手动改动后再恢复。不为清除标记关闭未保存标签。最终保存、重开并复核实际网络、铺铜和 DRC，单次飞线总数不能代替这些检查。

离线测试用 `node --test tests/test_routing_view.js`。测试覆盖读写保护、失败处理、恢复及中途延后检查，画面效果仍以目标客户端为准。
