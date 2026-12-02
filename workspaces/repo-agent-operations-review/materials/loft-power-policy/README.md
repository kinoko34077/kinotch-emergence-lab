# 給電喪失時の縮退運転 — 検証候補

[作業机 #5](https://github.com/kinoko34077/kinotch-emergence-lab/issues/5) 、[統合正本 #1045](https://github.com/kinoko34077/devflow/issues/1045) 、[共通予約 #1120](https://github.com/kinoko34077/devflow/issues/1120) 。

## 必要性・範囲

電源断に伴う作業損失を減らすため、既存実行入口の開始判定・取消/チェックポイント・復帰検証を利用する。独立daemon、AI監視、RTC、自動休止・起床、第二の状態DBは作らない。これは公開可能な小規模の実験であり、正式な共通実装・導入済みサービスではない。

- LinuxのMains状態を通常権限で読み、充電停止と給電停止を区別する。Mains以外の入力を持つ機種では別途既存OS adapterを確認する。
- power-sensitive jobの開始判定だけを追加する。軽量な監視、成果保全、OSの低電池保護を全停止させない。
- 給電喪失/不明時は新規対象jobをHOLD。実行中は既存Supervisorへ有限のcheckpoint/停止要求。AIによる区切り判断は余裕がある場合のみ。期限到達・低電池時は対象jobの停止を優先。
- 復電しても中断中のjobを復活させない。旧jobの停止・結果確認・現在の権限等を既存Ownerで照合した後に、新規実行の電源条件だけを満たす。Claim、実行権限、再試行許可、公開権限を付与しない。
- drainingの記録、期限、criticalの根拠は既存Ownerの責務。ここに新しい状態ストアや固定閾値は置かない。AC信号の安定確認、電池実力、対象jobの選別は実機受入の条件。

## 検証

`python3 -B -m unittest -v test_power_policy`

合成fixtureと副作用なしの判定試験。実電源断・実行中ジョブの停止・結果不明の回復・実機導入は別の受入条件。既存Ownerの取消/復旧契約を照合してから必要な部分だけ移管する。実機固有の設定・権限・認証情報はここに置かない。
