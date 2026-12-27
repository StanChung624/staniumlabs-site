# WayMate 每月地點更新

每月 3 日台灣時間 10:37 排程執行 **Road places**。高速公路局與中油資料要一起取得，便利商店則使用 Geofabrik 的台灣地圖。若一組下載失敗，報告開頭會標明缺少哪一組，另一組仍可更新。地點未變就保留原檔，手機不用重抓。

## 店名

兩份資料都有 `name` 欄。服務區與中油用政府資料的名稱，便利商店用 OpenStreetMap 的店名，去掉品牌字樣，沒有可靠店名就留空。站名寫明暫停營業、整修或籌備中的加油站不列入。店名與營業時間變動也算地點有變。缺少店名欄位，或任一類的店名減少超過 5% 時，檢查不會通過。WayMate 3.5（9）起不接受沒有店名欄位的檔案。

`build.py` 與 `check.py` 和 App 專案的 `tools/road-places/` 相同，修改時兩邊一起改。

## 審核與發布

到 GitHub 的 Actions 查看摘要，核對各類筆數、增減與搬動位置。確認無誤後，合併從 `road-places-update` 到 `main` 的 PR。若 Actions 無法建立 PR，請從「WayMate 每月地點更新」議題中的比較連結建立 PR，再審核合併。每次提案都會從 main 重建分支，請勿在該分支手動修改。

## 檢查未通過

紅色執行結果表示更新失敗或遭拒。先看摘要與執行紀錄。若來源暫時無法讀取，稍後到 **Actions → Road places → Run workflow** 重跑。若任一類筆數變化超過 5%、服務區方向或加油資訊異常，請核對原始資料及 `fixes-tw.json`。若地點有變但版本沒有提高，請等較新的來源再跑。請勿只改版本日期。

## 手動執行

在網站根目錄使用 Python 3.10 以上版本，只需要標準函式庫。以下指令會下載資料，檢查通過後直接替換 `waymate/places/` 中有變動的檔案。

```sh
work=$(mktemp -d)
python3 tools/road-places/update.py "$work"
cat "$work/report.md"
```

離線試跑時，將來源放在 `$raw` 指向的資料夾。道路組需要 `service-areas.csv` 和 `cpc.json`。地圖組優先讀取 `taiwan.osm.pbf` 或 `taiwan-latest.osm.pbf`，若有同名的 `.md5` 會一併驗證。也可直接提供 `osm.json`。

```sh
work=$(mktemp -d)
cp -R waymate/places "$work/published"
python3 tools/road-places/update.py "$work" --raw "$raw" --published "$work/published"
python3 tools/road-places/test.py
```

更新程式回傳 0 表示已替換，3 表示沒有變動，1 表示未通過或執行失敗。請勿將來源檔或工作目錄加入網站。
