"""Multi-market stock catalog and 4-layer search resolver for Rakuten Securities markets (JP, US, HK/CN, ASEAN).

Search layers:
1. Built-in featured catalog (JP / US / HK / ASEAN with Japanese aliases & readings)
2. Official JPX TSE listed master (`data/jpx_stocks.json`, ~4,450 Prime/Standard/Growth/REIT/ETF issues)
3. Yahoo!ファイナンス日本 live search (supports Japanese kanji/katakana queries for JP & US/foreign stocks)
4. Yahoo Finance global search API (supports English names & global tickers across US/HK/ASEAN)
"""
from __future__ import annotations

import io
import json
import re
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
from typing import Any, Dict, List, Optional

import httpx
from bs4 import BeautifulSoup

from .config import DATA_DIR, RAKUTEN_MARKETS, detect_market_from_symbol
from .models import SearchResult

JPX_MASTER_PATH = DATA_DIR / "jpx_stocks.json"
JPX_LIST_PAGE_URL = "https://www.jpx.co.jp/markets/statistics-equities/misc/01.html"
JPX_DEFAULT_XLSX_URL = "https://www.jpx.co.jp/markets/statistics-equities/misc/tvdivq0000001vg2-att/data_j.xlsx"

# 楽天証券取扱の主要銘柄カタログ（日本語名・読み・英語名・コードの即時検索用）
# (symbol, name_ja, name_en, market, sector, aliases)
BUILT_IN_CATALOG: List[tuple[str, str, str, str, str, str]] = [
    # 日本株 (東証 .T)
    ("7203.T", "トヨタ自動車", "Toyota Motor", "JP", "輸送用機器", "とよた toyota 7203"),
    ("6758.T", "ソニーグループ", "Sony Group", "JP", "電気機器", "そにー sony 6758"),
    ("7974.T", "任天堂", "Nintendo", "JP", "その他製品", "にんてんどう nintendo 7974"),
    ("8058.T", "三菱商事", "Mitsubishi Corp", "JP", "卸売業", "みつびししょうじ mitsubishi 8058"),
    ("8031.T", "三井物産", "Mitsui & Co", "JP", "卸売業", "みついぶっさん mitsui 8031"),
    ("8001.T", "伊藤忠商事", "ITOCHU", "JP", "卸売業", "いとうちゅう itochu 8001"),
    ("8053.T", "住友商事", "Sumitomo Corp", "JP", "卸売業", "すみともしょうじ sumitomo 8053"),
    ("8002.T", "丸紅", "Marubeni", "JP", "卸売業", "まるべに marubeni 8002"),
    ("8306.T", "三菱UFJフィナンシャル・グループ", "Mitsubishi UFJ Financial", "JP", "銀行業", "mufg みつびしufj 8306"),
    ("8316.T", "三井住友フィナンシャルグループ", "Sumitomo Mitsui Financial", "JP", "銀行業", "smfg みついすみとも 8316"),
    ("8411.T", "みずほフィナンシャルグループ", "Mizuho Financial", "JP", "銀行業", "みずほ mizuho 8411"),
    ("9984.T", "ソフトバンクグループ", "SoftBank Group", "JP", "情報・通信業", "sbg そふとばんく 9984"),
    ("9434.T", "ソフトバンク", "SoftBank Corp", "JP", "情報・通信業", "そふとばんく 9434"),
    ("9432.T", "日本電信電話 (NTT)", "NTT", "JP", "情報・通信業", "ntt えぬてぃーてぃー 9432"),
    ("9433.T", "KDDI", "KDDI Corp", "JP", "情報・通信業", "au けーでぃーでぃーあい 9433"),
    ("6861.T", "キーエンス", "Keyence", "JP", "電気機器", "きーえんす keyence 6861"),
    ("8035.T", "東京エレクトロン", "Tokyo Electron", "JP", "電気機器", "とうきょうえれくとろん tel 8035"),
    ("6857.T", "アドバンテスト", "Advantest", "JP", "電気機器", "あどばんてすと advantest 6857"),
    ("6146.T", "ディスコ", "Disco Corp", "JP", "機械", "でぃすこ disco 6146"),
    ("6920.T", "レーザーテック", "Lasertec", "JP", "電気機器", "れーざーてっく lasertec 6920"),
    ("6501.T", "日立製作所", "Hitachi", "JP", "電気機器", "ひたち hitachi 6501"),
    ("6503.T", "三菱電機", "Mitsubishi Electric", "JP", "電気機器", "みつびしでんき 6503"),
    ("7011.T", "三菱重工業", "Mitsubishi Heavy Industries", "JP", "機械", "みつびしじゅうこう mhi 7011"),
    ("7012.T", "川崎重工業", "Kawasaki Heavy Industries", "JP", "輸送用機器", "かわさきじゅうこう khi 7012"),
    ("7013.T", "IHI", "IHI Corp", "JP", "機械", "あいえいちあい 7013"),
    ("9983.T", "ファーストリテイリング", "Fast Retailing", "JP", "小売業", "ユニクロ uniqlo 9983"),
    ("4063.T", "信越化学工業", "Shin-Etsu Chemical", "JP", "化学", "しんえつかがく 4063"),
    ("4502.T", "武田薬品工業", "Takeda Pharmaceutical", "JP", "医薬品", "たけだやくひん takeda 4502"),
    ("4519.T", "中外製薬", "Chugai Pharmaceutical", "JP", "医薬品", "ちゅうがいせいやく 4519"),
    ("4568.T", "第一三共", "Daiichi Sankyo", "JP", "医薬品", "だいいちさんきょう 4568"),
    ("6098.T", "リクルートホールディングス", "Recruit Holdings", "JP", "サービス業", "りくるーと recruit 6098"),
    ("4661.T", "オリエンタルランド", "Oriental Land", "JP", "サービス業", "ディズニー olc 4661"),
    ("2914.T", "日本たばこ産業 (JT)", "Japan Tobacco", "JP", "食料品", "jt じぇいてぃー 2914"),
    ("7267.T", "本田技研工業 (ホンダ)", "Honda Motor", "JP", "輸送用機器", "ほんだ honda 7267"),
    ("6902.T", "デンソー", "Denso", "JP", "輸送用機器", "でんそー denso 6902"),
    ("6367.T", "ダイキン工業", "Daikin Industries", "JP", "機械", "だいきん daikin 6367"),
    ("6954.T", "ファナック", "Fanuc", "JP", "電気機器", "ふぁなっく fanuc 6954"),
    ("6981.T", "村田製作所", "Murata Manufacturing", "JP", "電気機器", "むらたせいさくしょ murata 6981"),
    ("6762.T", "TDK", "TDK Corp", "JP", "電気機器", "てぃーでぃーけー 6762"),
    ("4755.T", "楽天グループ", "Rakuten Group", "JP", "サービス業", "らくてん rakuten 4755"),
    ("3382.T", "セブン＆アイ・ホールディングス", "Seven & i Holdings", "JP", "小売業", "せぶん seven 3382"),
    ("8267.T", "イオン", "AEON", "JP", "小売業", "いおん aeon 8267"),
    ("9020.T", "東日本旅客鉄道 (JR東日本)", "JR East", "JP", "陸運業", "jrひがしにほん 9020"),
    ("9022.T", "東海旅客鉄道 (JR東海)", "JR Central", "JP", "陸運業", "jrとうかい 9022"),
    ("9202.T", "ANAホールディングス", "ANA Holdings", "JP", "空運業", "えーえぬえー 全日空 ana 9202"),
    ("9201.T", "日本航空 (JAL)", "Japan Airlines", "JP", "空運業", "じゃる jal 9201"),
    ("9101.T", "日本郵船", "NYK Line", "JP", "海運業", "にっぽんゆうせん nyk 9101"),
    ("9104.T", "商船三井", "Mitsui O.S.K. Lines", "JP", "海運業", "しょうせんみつい mol 9104"),
    ("8766.T", "東京海上ホールディングス", "Tokio Marine", "JP", "保険業", "とうきょうかいじょう 8766"),
    ("8591.T", "オリックス", "ORIX", "JP", "その他金融業", "おりっくす orix 8591"),
    ("5401.T", "日本製鉄", "Nippon Steel", "JP", "鉄鋼", "にっぽんせいてつ 5401"),
    ("1605.T", "INPEX", "INPEX Corp", "JP", "鉱業", "いんぺっくす 1605"),
    ("2802.T", "味の素", "Ajinomoto", "JP", "食料品", "あじのもと ajinomoto 2802"),
    ("4901.T", "富士フイルムホールディングス", "Fujifilm Holdings", "JP", "化学", "ふじふいるむ fujifilm 4901"),
    ("7751.T", "キヤノン", "Canon", "JP", "電気機器", "きゃのん canon 7751"),
    ("6273.T", "SMC", "SMC Corp", "JP", "機械", "えすえむしー 6273"),
    ("6594.T", "ニデック", "Nidec", "JP", "電気機器", "日本電産 にでっく nidec 6594"),
    ("4385.T", "メルカリ", "Mercari", "JP", "情報・通信業", "めるかり mercari 4385"),
    ("9697.T", "カプコン", "Capcom", "JP", "情報・通信業", "かぷこん capcom 9697"),
    ("7832.T", "バンダイナムコホールディングス", "Bandai Namco", "JP", "その他製品", "ばんだいなむこ 7832"),
    ("8801.T", "三井不動産", "Mitsui Fudosan", "JP", "不動産業", "みついふどうさん 8801"),
    ("8802.T", "三菱地所", "Mitsubishi Estate", "JP", "不動産業", "みつびしじしょ 8802"),
    ("9301.T", "三菱倉庫", "Mitsubishi Logistics", "JP", "倉庫・運輸関連業", "みつびしそうこ mitsubishi logistics 9301"),
    ("1925.T", "大和ハウス工業", "Daiwa House", "JP", "建設業", "だいわはうす 1925"),
    ("1928.T", "積水ハウス", "Sekisui House", "JP", "建設業", "せきすいはうす 1928"),
    ("2502.T", "アサヒグループホールディングス", "Asahi Group", "JP", "食料品", "あさひビール asahi 2502"),
    ("2503.T", "キリンホールディングス", "Kirin Holdings", "JP", "食料品", "きりん kirin 2503"),
    ("4452.T", "花王", "Kao Corp", "JP", "化学", "かおう kao 4452"),
    ("4911.T", "資生堂", "Shiseido", "JP", "化学", "しせいどう shiseido 4911"),

    # 米国株 (NYSE / NASDAQ)
    ("AAPL", "アップル (Apple)", "Apple Inc.", "US", "Technology", "あっぷる apple iphone"),
    ("MSFT", "マイクロソフト (Microsoft)", "Microsoft Corp.", "US", "Technology", "まいくろそふと microsoft"),
    ("NVDA", "エヌビディア (NVIDIA)", "NVIDIA Corp.", "US", "Semiconductors", "えぬびでぃあ nvidia ai"),
    ("GOOGL", "アルファベット (Google)", "Alphabet Inc.", "US", "Communication", "ぐーぐる google alphabet"),
    ("AMZN", "アマゾン (Amazon)", "Amazon.com Inc.", "US", "Consumer Cyclical", "あまぞん amazon aws"),
    ("META", "メタ・プラットフォームズ (Meta)", "Meta Platforms", "US", "Communication", "めた facebook instagram meta"),
    ("TSLA", "テスラ (Tesla)", "Tesla Inc.", "US", "Automotive", "てすら tesla ev"),
    ("AVGO", "ブロードコム (Broadcom)", "Broadcom Inc.", "US", "Semiconductors", "ぶろーどこむ broadcom"),
    ("BRK-B", "バークシャー・ハサウェイ B", "Berkshire Hathaway B", "US", "Financials", "ばーくしゃー バフェット berkshire"),
    ("LLY", "イーライ・リリー (Eli Lilly)", "Eli Lilly and Co.", "US", "Healthcare", "いーらいりりー lilly"),
    ("JPM", "JPモルガン・チェース", "JPMorgan Chase", "US", "Financials", "jpもるがん jpmorgan"),
    ("V", "ビザ (Visa)", "Visa Inc.", "US", "Financials", "びざ visa"),
    ("MA", "マスターカード (Mastercard)", "Mastercard Inc.", "US", "Financials", "ますたーかーど mastercard"),
    ("WMT", "ウォルマート (Walmart)", "Walmart Inc.", "US", "Consumer Defensive", "うぉるまーと walmart"),
    ("COST", "コストコ (Costco)", "Costco Wholesale", "US", "Consumer Defensive", "こすとこ costco"),
    ("KO", "コカ・コーラ (Coca-Cola)", "The Coca-Cola Co.", "US", "Consumer Defensive", "こかこーら cocacola"),
    ("PG", "P&G (プロクター・アンド・ギャンブル)", "Procter & Gamble", "US", "Consumer Defensive", "ぴーあんどじー pg"),
    ("JNJ", "ジョンソン・エンド・ジョンソン", "Johnson & Johnson", "US", "Healthcare", "じょんそん jnj"),
    ("MCD", "マクドナルド (McDonald's)", "McDonald's Corp.", "US", "Consumer Cyclical", "まくどなるど mcdonalds"),
    ("DIS", "ウォルト・ディズニー", "Walt Disney Co.", "US", "Communication", "でぃずにー disney"),
    ("NFLX", "ネットフリックス (Netflix)", "Netflix Inc.", "US", "Communication", "ねっとふりっくす netflix"),
    ("AMD", "AMD (アドバンスト・マイクロ・デバイセズ)", "Advanced Micro Devices", "US", "Semiconductors", "えーえむでぃー amd"),
    ("INTC", "インテル (Intel)", "Intel Corp.", "US", "Semiconductors", "いんてる intel"),
    ("PLTR", "パランティア (Palantir)", "Palantir Technologies", "US", "Technology", "ぱらんてぃあ palantir"),
    ("CRM", "セールスフォース (Salesforce)", "Salesforce Inc.", "US", "Technology", "せーるすふぉーす salesforce"),
    ("ORCL", "オラクル (Oracle)", "Oracle Corp.", "US", "Technology", "おらくる oracle"),
    ("XOM", "エクソンモービル (Exxon Mobil)", "Exxon Mobil Corp.", "US", "Energy", "えくそん exxon"),
    ("TSM", "TSMC (台湾積体電路製造 ADR)", "Taiwan Semiconductor ADR", "US", "Semiconductors", "tsmc 台湾セミコンダクター"),
    ("ARM", "アーム・ホールディングス (Arm)", "Arm Holdings plc", "US", "Semiconductors", "あーむ arm"),

    # 中国・香港株 (HKEX .HK / A株 .SS .SZ) — 楽天証券中国株式
    ("0700.HK", "テンセント (騰訊控股)", "Tencent Holdings", "HK", "Communication", "てんせんと tencent 700 0700"),
    ("9988.HK", "アリババ・グループ (阿里巴巴)", "Alibaba Group", "HK", "Consumer Cyclical", "ありばば alibaba 9988"),
    ("1211.HK", "BYD (比亜迪)", "BYD Company", "HK", "Automotive", "びーわいでぃー byd 1211"),
    ("1810.HK", "シャオミ (小米集団)", "Xiaomi Corp.", "HK", "Technology", "しゃおみ xiaomi 1810"),
    ("3690.HK", "美団 (Meituan)", "Meituan", "HK", "Consumer Cyclical", "めいとぅあん びだん meituan 3690"),
    ("9618.HK", "JDドットコム (京東集団)", "JD.com Inc.", "HK", "Consumer Cyclical", "じぇいでぃー jd 9618"),
    ("9999.HK", "ネットイース (網易)", "NetEase Inc.", "HK", "Communication", "ねっといーす netease 9999"),
    ("0941.HK", "チャイナ・モバイル (中国移動)", "China Mobile", "HK", "Communication", "ちゃいなもばいる 941 0941"),
    ("1299.HK", "AIAグループ (友邦保険)", "AIA Group", "HK", "Financials", "えーあいえー aia 1299"),
    ("0005.HK", "HSBCホールディングス", "HSBC Holdings", "HK", "Financials", "えいちえすびーしー hsbc 5 0005"),
    ("0388.HK", "香港取引所 (HKEX)", "Hong Kong Exchanges", "HK", "Financials", "ほんこんとりひきじょ hkex 388 0388"),
    ("2318.HK", "中国平安保険 (Ping An)", "Ping An Insurance", "HK", "Financials", "へいあんほけん ping an 2318"),
    ("0883.HK", "CNOOC (中国海洋石油)", "CNOOC Ltd.", "HK", "Energy", "しーぬっく cnooc 883 0883"),
    ("600519.SS", "貴州茅台酒 (Kweichow Moutai)", "Kweichow Moutai", "HK", "Consumer Defensive", "まおたい moutai 600519"),

    # シンガポール株 (SGX .SI) — 楽天証券アセアン株式
    ("D05.SI", "DBSグループ (DBS Group)", "DBS Group Holdings", "SG", "Financials", "dbs しんがぽーる銀行 d05"),
    ("O39.SI", "OCBC銀行 (華僑銀行)", "Oversea-Chinese Banking", "SG", "Financials", "ocbc o39"),
    ("U11.SI", "UOB (大華銀行)", "United Overseas Bank", "SG", "Financials", "uob u11"),
    ("C6L.SI", "シンガポール航空 (SIA)", "Singapore Airlines", "SG", "Industrials", "しんがぽーるこうくう sia c6l"),
    ("Z74.SI", "シングテル (Singtel)", "Singapore Telecom", "SG", "Communication", "しんぐてる singtel z74"),
    ("C38U.SI", "キャピタランド統合商業トラスト", "CapitaLand Integrated Commercial", "SG", "Real Estate", "きゃぴたらんど capitaland"),
    ("BN4.SI", "ケッペル (Keppel)", "Keppel Ltd.", "SG", "Industrials", "けっぺる keppel bn4"),

    # タイ株 (SET .BK) — 楽天証券アセアン株式
    ("PTT.BK", "PTT (タイ石油公社)", "PTT Public Company", "TH", "Energy", "ぴーてぃーてぃー タイ石油 ptt"),
    ("ADVANC.BK", "AIS (アドバンスト・インフォ・サービス)", "Advanced Info Service", "TH", "Communication", "えーあいえす ais advanc"),
    ("AOT.BK", "タイ空港公社 (Airports of Thailand)", "Airports of Thailand", "TH", "Industrials", "たいくうこう aot"),
    ("CPALL.BK", "CPオール (タイ セブンイレブン)", "CP ALL Public Co.", "TH", "Consumer Defensive", "しーぴーおーる cpall"),
    ("BDMS.BK", "バンコク・ドゥシット・メディカル", "Bangkok Dusit Medical", "TH", "Healthcare", "ばんこく病院 bdms"),
    ("KBANK.BK", "カシコン銀行 (Kasikornbank)", "Kasikornbank", "TH", "Financials", "かしこん kbank"),
    ("DELTA.BK", "デルタ電子タイランド", "Delta Electronics Thailand", "TH", "Technology", "でるた delta"),

    # マレーシア株 (Bursa .KL) — 楽天証券アセアン株式
    ("1155.KL", "メイバンク (Maybank)", "Malayan Banking Bhd", "MY", "Financials", "めいばんく maybank 1155"),
    ("1295.KL", "パブリック・バンク (Public Bank)", "Public Bank Bhd", "MY", "Financials", "ぱぶりっくばんく 1295"),
    ("1023.KL", "CIMBグループ", "CIMB Group Holdings", "MY", "Financials", "しーあいえむびー cimb 1023"),
    ("5347.KL", "テナガ・ナショナル (Tenaga Nasional)", "Tenaga Nasional Bhd", "MY", "Utilities", "てなが tenaga 5347"),
    ("5225.KL", "IHHヘルスケア", "IHH Healthcare Bhd", "MY", "Healthcare", "ihh 5225"),

    # インドネシア株 (IDX .JK) — 楽天証券アセアン株式
    ("BBCA.JK", "バンク・セントラル・アジア (BCA)", "Bank Central Asia", "ID", "Financials", "bca いんどねしあ銀行 bbca"),
    ("BBRI.JK", "バンク・ラヤット・インドネシア (BRI)", "Bank Rakyat Indonesia", "ID", "Financials", "bri bbri"),
    ("BMRI.JK", "バンク・マンディリ (Mandiri)", "Bank Mandiri", "ID", "Financials", "まんでぃり mandiri bmri"),
    ("TLKM.JK", "テルコム・インドネシア (Telkom)", "Telkom Indonesia", "ID", "Communication", "てるこむ telkom tlkm"),
    ("ASII.JK", "アストラ・インターナショナル", "Astra International", "ID", "Industrials", "あすとら astra asii"),
    ("ICBP.JK", "インドフードCBP (Indofood)", "Indofood CBP Sukses", "ID", "Consumer Defensive", "いんどふーど indofood icbp"),

    # 台湾株 (TWSE .TW)
    ("2330.TW", "TSMC (台湾積体電路製造)", "Taiwan Semiconductor Mfg", "TW", "Semiconductors", "tsmc たいわんせみこんだくたー 2330"),
    ("2317.TW", "鴻海精密工業 (フォックスコン)", "Hon Hai Precision (Foxconn)", "TW", "Technology", "ほんはい ふぉっくすこん foxconn 2317"),
    ("2454.TW", "メディアテック (MediaTek)", "MediaTek Inc.", "TW", "Semiconductors", "めでぃあてっく mediatek 2454"),

    # 韓国株 (KRX .KS)
    ("005930.KS", "サムスン電子 (Samsung Electronics)", "Samsung Electronics", "KR", "Technology", "さむすん samsung 005930"),
    ("000660.KS", "SKハイニックス (SK Hynix)", "SK Hynix Inc.", "KR", "Semiconductors", "はいにっくす sk hynix 000660"),
    ("005380.KS", "現代自動車 (Hyundai Motor)", "Hyundai Motor Co.", "KR", "Automotive", "ひゅんだい hyundai 005380"),

    # インド株 (NSE .NS)
    ("RELIANCE.NS", "リライアンス・インダストリーズ", "Reliance Industries", "IN", "Energy", "りらいあんす reliance"),
    ("TCS.NS", "タタ・コンサルタンシー (TCS)", "Tata Consultancy Services", "IN", "Technology", "たた tcs tata"),
    ("HDFCBANK.NS", "HDFC銀行 (HDFC Bank)", "HDFC Bank Ltd.", "IN", "Financials", "hdfc いんど銀行"),

    # 欧州株 (オランダ・仏・独・英・スイス・北欧)
    ("ASML.AS", "ASMLホールディング", "ASML Holding N.V.", "EU", "Semiconductors", "えーえすえむえる asml"),
    ("MC.PA", "LVMH モエ・ヘネシー・ルイ・ヴィトン", "LVMH Moet Hennessy", "EU", "Consumer Cyclical", "るいびとん lvmh"),
    ("RMS.PA", "エルメス (Hermes)", "Hermes International", "EU", "Consumer Cyclical", "えるめす hermes"),
    ("NOVO-B.CO", "ノボ・ノルディスク (Novo Nordisk)", "Novo Nordisk A/S", "EU", "Healthcare", "のぼのるでぃすく novo nordisk"),
    ("SAP.DE", "SAP SE", "SAP SE", "EU", "Technology", "えすえーぴー sap"),
    ("SIE.DE", "シーメンス (Siemens)", "Siemens AG", "EU", "Industrials", "しーめんす siemens"),
    ("NESN.SW", "ネスレ (Nestle)", "Nestle S.A.", "EU", "Consumer Defensive", "ねすれ nestle"),
    ("AZN.L", "アストラゼネカ (AstraZeneca)", "AstraZeneca PLC", "EU", "Healthcare", "あすとらぜねか astrazeneca"),
    ("SHEL.L", "シェル (Shell)", "Shell plc", "EU", "Energy", "しぇる shell"),

    # 豪州・カナダ株
    ("BHP.AX", "BHPグループ (BHP Group)", "BHP Group Ltd.", "AU", "Basic Materials", "bhp ごうしゅう資源"),
    ("CBA.AX", "コモンウェルス銀行 (CBA)", "Commonwealth Bank of Australia", "AU", "Financials", "こもんうぇるす cba"),
    ("SHOP.TO", "ショッピファイ (Shopify TSX)", "Shopify Inc.", "CA", "Technology", "しょっぴふぁい shopify"),
    ("RY.TO", "ロイヤル・バンク・オブ・カナダ", "Royal Bank of Canada", "CA", "Financials", "かなだ銀行 rbc"),
]

CATALOG_BY_SYMBOL: Dict[str, tuple[str, str, str, str, str, str]] = {
    row[0].upper(): row for row in BUILT_IN_CATALOG
}

# Loaded lazily from data/jpx_stocks.json (~4,450 TSE issues)
_JPX_ITEMS: List[Dict[str, str]] = []
_JPX_BY_SYMBOL: Dict[str, Dict[str, str]] = {}
_JPX_META: Dict[str, Any] = {"as_of": "", "count": 0}


def _norm_text(s: str) -> str:
    """Normalize Japanese & ASCII query text (NFKC, lowercase, katakana->hiragana, strip spaces/dots)."""
    t = unicodedata.normalize("NFKC", s or "").lower().strip()
    # Convert full-width Katakana to Hiragana so ひらがな / カタカナ match interchangeably
    out = []
    for ch in t:
        code = ord(ch)
        if 0x30A1 <= code <= 0x30F6:
            out.append(chr(code - 0x60))
        else:
            out.append(ch)
    return "".join(out)


def _strip_corp_noise(s: str) -> str:
    return re.sub(r"[\s・\-\.\(\)（）株式会社会社\(\)株]+", "", s)


def _load_jpx_master() -> None:
    global _JPX_ITEMS, _JPX_BY_SYMBOL, _JPX_META
    if _JPX_ITEMS:
        return
    if not JPX_MASTER_PATH.exists():
        return
    try:
        raw = json.loads(JPX_MASTER_PATH.read_text(encoding="utf-8"))
        items = raw.get("items", [])
        loaded: List[Dict[str, str]] = []
        by_sym: Dict[str, Dict[str, str]] = {}
        for it in items:
            code = str(it.get("c", "")).strip().upper()
            name = str(it.get("n", "")).strip()
            if not code or not name:
                continue
            sym = f"{code}.T"
            rec = {
                "symbol": sym,
                "code": code,
                "name": name,
                "name_norm": _norm_text(name),
                "name_compact": _strip_corp_noise(_norm_text(name)),
                "segment": str(it.get("m", "")),
                "sector": str(it.get("s", "")),
            }
            loaded.append(rec)
            by_sym[sym] = rec
        _JPX_ITEMS = loaded
        _JPX_BY_SYMBOL = by_sym
        _JPX_META = {"as_of": raw.get("as_of", ""), "count": len(loaded)}
    except Exception:
        pass


def get_jpx_master_info() -> Dict[str, Any]:
    _load_jpx_master()
    return dict(_JPX_META)


async def refresh_jpx_master() -> Dict[str, Any]:
    """Download the latest official JPX TSE listed issues Excel and rebuild data/jpx_stocks.json."""
    global _JPX_ITEMS, _JPX_BY_SYMBOL, _JPX_META
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    async with httpx.AsyncClient(timeout=20.0, headers=headers, follow_redirects=True) as client:
        xlsx_url = JPX_DEFAULT_XLSX_URL
        try:
            page = await client.get(JPX_LIST_PAGE_URL)
            if page.status_code == 200:
                m = re.search(r'href="([^"]+\.xlsx)"', page.text)
                if m:
                    href = m.group(1)
                    xlsx_url = href if href.startswith("http") else f"https://www.jpx.co.jp{href}"
        except Exception:
            pass
        resp = await client.get(xlsx_url)
        resp.raise_for_status()

    zf = zipfile.ZipFile(io.BytesIO(resp.content))
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    ss_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
    shared = ["".join(t.text or "" for t in si.findall(".//m:t", ns)) for si in ss_root.findall("m:si", ns)]
    ws_root = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))

    def col_idx(cell_ref: str) -> int:
        letters = "".join(ch for ch in cell_ref if ch.isalpha())
        idx = 0
        for ch in letters:
            idx = idx * 26 + (ord(ch.upper()) - ord("A") + 1)
        return idx - 1

    items = []
    as_of = ""
    for row_i, row in enumerate(ws_root.findall(".//m:sheetData/m:row", ns)):
        cols: Dict[int, str] = {}
        for c in row.findall("m:c", ns):
            ci = col_idx(c.attrib.get("r", "A1"))
            t = c.attrib.get("t")
            v = c.find("m:v", ns)
            if v is None:
                val = ""
            elif t == "s":
                val = shared[int(v.text or "0")]
            else:
                val = v.text or ""
            cols[ci] = val.strip()
        if row_i == 0:
            continue
        code = cols.get(1, "").upper()
        name = unicodedata.normalize("NFKC", cols.get(2, "")).strip()
        segment = cols.get(3, "")
        sector33 = cols.get(5, "")
        if not code or not name:
            continue
        if not as_of and cols.get(0):
            as_of = cols[0]
        if sector33 == "-":
            sector33 = segment
        items.append({"c": code, "n": name, "m": segment, "s": sector33})

    payload = {"as_of": as_of, "count": len(items), "items": items}
    JPX_MASTER_PATH.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    _JPX_ITEMS = []
    _JPX_BY_SYMBOL = {}
    _load_jpx_master()
    return {"ok": True, "as_of": as_of, "count": len(items)}


def get_catalog_entry(symbol: str) -> Optional[Dict[str, str]]:
    """Lookup Japanese name, market, and sector from featured catalog OR full 4,450-stock JPX master."""
    sym = symbol.upper().strip()
    row = CATALOG_BY_SYMBOL.get(sym)
    if row:
        s_code, name_ja, name_en, market, sector, _ = row
        m = RAKUTEN_MARKETS[market]
        market_label = m["label"]
        if market == "JP":
            _load_jpx_master()
            jpx = _JPX_BY_SYMBOL.get(sym)
            if jpx and jpx.get("segment"):
                seg_short = jpx["segment"].replace("（内国株式）", "").replace("（外国株式）", "")
                if seg_short:
                    market_label = f"日本株（東証{seg_short}）"
                if not sector and jpx.get("sector"):
                    sector = jpx["sector"]
        return {
            "symbol": s_code,
            "name": name_ja,
            "name_en": name_en,
            "market": market,
            "market_label": market_label,
            "rakuten_category": m["rakuten_category"],
            "flag": m["flag"],
            "sector": sector,
        }

    _load_jpx_master()
    jpx = _JPX_BY_SYMBOL.get(sym)
    if jpx:
        m = RAKUTEN_MARKETS["JP"]
        seg_short = jpx["segment"].replace("（内国株式）", "").replace("（外国株式）", "")
        return {
            "symbol": jpx["symbol"],
            "name": jpx["name"],
            "name_en": jpx["name"],
            "market": "JP",
            "market_label": f"日本株（東証{seg_short}）" if seg_short else m["label"],
            "rakuten_category": m["rakuten_category"],
            "flag": m["flag"],
            "sector": jpx["sector"],
        }
    return None


def normalize_direct_symbol(query: str, market_filter: str = "ALL") -> Optional[str]:
    """Convert raw user ticker input like '7203', '9301', '215A', '0700', 'NVDA' into canonical Yahoo symbol."""
    q = unicodedata.normalize("NFKC", query or "").strip().upper()
    if not q:
        return None

    # Already has an explicit suffix like .T, .HK, .SI, .BK, .KL, .JK, .SS, .SZ
    if re.match(r"^[A-Z0-9\-]+\.[A-Z]{1,3}$", q):
        return q

    # Japanese 4-digit code (or 2024+ TSE alphanumeric 4-char code like 141A, 215A, 255A)
    if re.match(r"^\d{4}$", q):
        if market_filter == "HK":
            return f"{q.zfill(4)}.HK"
        if market_filter == "MY":
            return f"{q}.KL"
        return f"{q}.T"

    if re.match(r"^\d{3}[A-Z]$", q) or re.match(r"^\d[A-Z]\d[A-Z]$", q) or re.match(r"^\d{2}[A-Z]\d$", q):
        return f"{q}.T"

    # HK 1-5 digit with leading zeros like 00700 or 0700
    if market_filter == "HK" and re.match(r"^\d{1,5}$", q):
        num = q.lstrip("0") or "0"
        return f"{num.zfill(4)}.HK"

    # US ticker (1-5 letters, optional -B / -A class)
    if re.match(r"^[A-Z]{1,5}(\-[A-Z])?$", q):
        if market_filter == "SG":
            return f"{q}.SI"
        if market_filter == "TH":
            return f"{q}.BK"
        if market_filter == "ID":
            return f"{q}.JK"
        return q

    return None


def _matches_market_filter(market: str, market_filter: str) -> bool:
    if not market_filter or market_filter == "ALL":
        return True
    if market_filter == "ASEAN":
        return market in ("SG", "TH", "MY", "ID", "VN")
    if market_filter == "ASIA":
        return market in ("HK", "TW", "KR", "IN", "SG", "TH", "MY", "ID", "VN")
    if market_filter in ("EU_GLOBAL", "GLOBAL"):
        return market in ("EU", "AU", "CA", "GLOBAL")
    return market == market_filter


def _has_japanese_chars(text: str) -> bool:
    return bool(re.search(r"[\u3040-\u30ff\u3400-\u9fff]", text or ""))


def _search_jpx_local(query: str, limit: int = 12) -> List[tuple[int, SearchResult]]:
    """Fast local search across all ~4,450 official JPX TSE listed companies."""
    _load_jpx_master()
    if not _JPX_ITEMS:
        return []

    q_norm = _norm_text(query)
    q_compact = _strip_corp_noise(q_norm)
    q_upper = unicodedata.normalize("NFKC", query).strip().upper()
    q_tokens = [tok for tok in q_norm.split() if tok]
    m = RAKUTEN_MARKETS["JP"]

    hits: List[tuple[int, SearchResult]] = []
    for rec in _JPX_ITEMS:
        code = rec["code"]
        sym = rec["symbol"]
        name_norm = rec["name_norm"]
        name_compact = rec["name_compact"]
        score = 0
        if q_upper == code or q_upper == sym:
            score = 100
        elif name_norm == q_norm or (q_compact and name_compact == q_compact):
            score = 98
        elif name_norm.startswith(q_norm) or (q_compact and name_compact.startswith(q_compact)):
            score = 88
        elif code.startswith(q_upper):
            score = 84
        elif q_norm in name_norm or (q_compact and len(q_compact) >= 2 and q_compact in name_compact):
            score = 76
        elif len(q_tokens) > 1 and all(tok in f"{name_norm} {_norm_text(rec['sector'])} {code.lower()}" for tok in q_tokens):
            score = 62
        if score <= 0:
            continue

        # Slight tie-break boost for Prime > Standard > Growth > ETF/other
        if "プライム" in rec["segment"]:
            score += 3
        elif "スタンダード" in rec["segment"]:
            score += 1

        seg_short = rec["segment"].replace("（内国株式）", "").replace("（外国株式）", "")
        hits.append(
            (
                score,
                SearchResult(
                    symbol=sym,
                    name=rec["name"],
                    name_en=None,
                    market="JP",
                    market_label=f"東証{seg_short}" if seg_short else m["label"],
                    rakuten_category=m["rakuten_category"],
                    flag=m["flag"],
                    exchange="TSE",
                    sector=rec["sector"],
                    source="jpx",
                ),
            )
        )

    hits.sort(key=lambda x: (-x[0], len(x[1].name), x[1].symbol))
    return hits[:limit]


async def _search_yahoo_jp(query: str, market: str = "ALL", limit: int = 10) -> List[SearchResult]:
    """Query Yahoo!ファイナンス日本 search page — resolves Japanese names for JP and global stocks."""
    url = "https://finance.yahoo.co.jp/search/"
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    out: List[SearchResult] = []
    seen: set[str] = set()
    try:
        async with httpx.AsyncClient(timeout=5.5, headers=headers, follow_redirects=True) as client:
            resp = await client.get(url, params={"query": query})
            if resp.status_code != 200:
                return out
            soup = BeautifulSoup(resp.text, "lxml")
            for a in soup.select('a[href*="/quote/"]'):
                href = a.get("href", "")
                m_sym = re.search(r"/quote/([A-Za-z0-9\.\-\^]+)", href)
                if not m_sym:
                    continue
                sym = m_sym.group(1).upper()
                # Skip indices (^N225), FX (=X), and non-equity long fund codes
                if sym.startswith("^") or "=" in sym or len(sym) > 15:
                    continue
                if sym in seen:
                    continue

                txt = " ".join(a.get_text(" ", strip=True).split())
                if len(txt) < 4 or any(w in txt for w in ["チャート", "ニュース", "掲示板", "企業情報", "株主優待", "時系列"]):
                    continue

                clean_name = txt
                clean_name = re.sub(r"^[A-Z0-9\.\-]+\s+(?:東証[A-Z]+|名証[A-Z]*|福証|札証|NASDAQ|NYSE|AMEX|OTC|HKEX|SGX)\s*", "", clean_name)
                clean_name = re.split(r"\s+\d[\d,]*\.\d+|\s+\d{1,3}(?:,\d{3})+\s", clean_name)[0].strip()
                clean_name = re.sub(r"\s*\(株\)\s*", "", clean_name)
                clean_name = re.sub(r"\s*・\s*", "・", clean_name).strip()
                if not clean_name:
                    clean_name = sym

                m_code = detect_market_from_symbol(sym)
                if not _matches_market_filter(m_code, market):
                    continue

                seen.add(sym)
                m_meta = RAKUTEN_MARKETS.get(m_code, RAKUTEN_MARKETS["GLOBAL"])
                out.append(
                    SearchResult(
                        symbol=sym,
                        name=clean_name,
                        name_en=None,
                        market=m_code,
                        market_label=m_meta["label"],
                        rakuten_category=m_meta["rakuten_category"],
                        flag=m_meta["flag"],
                        source="yahoo_jp",
                    )
                )
                if len(out) >= limit:
                    break
    except Exception:
        return out
    return out


async def _search_yahoo_finance(query: str, market: str = "ALL", limit: int = 10) -> List[SearchResult]:
    """Query Yahoo Finance global autocomplete search endpoint across ALL worldwide exchanges."""
    url = "https://query2.finance.yahoo.com/v1/finance/search"
    params = {
        "q": query,
        "quotesCount": 18,
        "newsCount": 0,
        "enableFuzzyQuery": "true",
        "lang": "ja-JP",
        "region": "JP",
    }
    headers = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36"}
    out: List[SearchResult] = []
    try:
        async with httpx.AsyncClient(timeout=5.0, headers=headers) as client:
            resp = await client.get(url, params=params)
            if resp.status_code != 200:
                return out
            data = resp.json()
            for q_item in data.get("quotes", []):
                qtype = (q_item.get("quoteType") or "").upper()
                if qtype not in ("EQUITY", "ETF"):
                    continue
                sym = q_item.get("symbol", "").strip()
                if not sym:
                    continue
                exchange = q_item.get("exchange", "")
                m_code = detect_market_from_symbol(sym, exchange)
                if not _matches_market_filter(m_code, market):
                    continue
                m = RAKUTEN_MARKETS.get(m_code, RAKUTEN_MARKETS["GLOBAL"])
                cat = get_catalog_entry(sym)
                display_name = cat["name"] if cat else (q_item.get("shortname") or q_item.get("longname") or sym)
                name_en = q_item.get("longname") or q_item.get("shortname") or sym
                out.append(
                    SearchResult(
                        symbol=sym,
                        name=display_name,
                        name_en=name_en,
                        market=m_code,
                        market_label=m["label"],
                        rakuten_category=m["rakuten_category"],
                        flag=m["flag"],
                        exchange=exchange,
                        sector=(cat.get("sector") if cat else None) or q_item.get("sectorDisp") or q_item.get("sector"),
                        source="yahoo",
                    )
                )
                if len(out) >= limit:
                    break
    except Exception:
        return out
    return out


async def search_stocks(query: str, market: str = "ALL", limit: int = 12) -> List[SearchResult]:
    """Search across featured catalog, full 4,450-stock JPX master, Yahoo Finance JP, and Yahoo global search."""
    q = unicodedata.normalize("NFKC", query or "").strip()
    results: List[SearchResult] = []
    seen_symbols: set[str] = set()

    # Empty query: return popular featured picks for the chosen market
    if not q:
        for sym, name_ja, name_en, m_code, sector, _ in BUILT_IN_CATALOG:
            if not _matches_market_filter(m_code, market):
                continue
            m = RAKUTEN_MARKETS[m_code]
            results.append(
                SearchResult(
                    symbol=sym,
                    name=name_ja,
                    name_en=name_en,
                    market=m_code,
                    market_label=m["label"],
                    rakuten_category=m["rakuten_category"],
                    flag=m["flag"],
                    sector=sector,
                    source="catalog",
                )
            )
            if len(results) >= limit:
                break
        return results

    q_norm = _norm_text(q)
    q_upper = q.upper()
    q_compact = _strip_corp_noise(q_norm)

    # 1. Search built-in featured catalog + 4,450-stock JPX master and merge by relevance score
    scored_local: List[tuple[int, SearchResult]] = []

    for row in BUILT_IN_CATALOG:
        sym, name_ja, name_en, m_code, sector, aliases = row
        if not _matches_market_filter(m_code, market):
            continue
        sym_base = sym.split(".")[0].upper()
        name_ja_n = _norm_text(name_ja)
        name_en_n = _norm_text(name_en)
        aliases_n = _norm_text(aliases)
        haystack = f"{sym.lower()} {name_ja_n} {name_en_n} {aliases_n} {_norm_text(sector)}"
        score = 0
        if q_upper == sym.upper() or q_upper == sym_base:
            score = 104
        elif name_ja_n == q_norm or (q_compact and _strip_corp_noise(name_ja_n) == q_compact):
            score = 102
        elif sym.upper().startswith(q_upper) or sym_base.startswith(q_upper):
            score = 90
        elif name_ja_n.startswith(q_norm) or name_en_n.startswith(q_norm):
            score = 89
        elif q_norm in name_ja_n or q_norm in name_en_n:
            score = 80
        elif q_norm in aliases_n:
            score = 72
        elif all(tok in haystack for tok in q_norm.split()):
            score = 55
        if score > 0:
            m = RAKUTEN_MARKETS[m_code]
            scored_local.append(
                (
                    score,
                    SearchResult(
                        symbol=sym,
                        name=name_ja,
                        name_en=name_en,
                        market=m_code,
                        market_label=m["label"],
                        rakuten_category=m["rakuten_category"],
                        flag=m["flag"],
                        sector=sector,
                        source="catalog",
                    ),
                )
            )

    if _matches_market_filter("JP", market):
        scored_local.extend(_search_jpx_local(q, limit=limit * 2))

    scored_local.sort(key=lambda x: (-x[0], len(x[1].name), x[1].symbol))
    for _, item in scored_local:
        if item.symbol.upper() in seen_symbols:
            continue
        seen_symbols.add(item.symbol.upper())
        results.append(item)
        if len(results) >= limit:
            break

    # 2. Live Yahoo!ファイナンス日本 search when query contains Japanese and local matches are few
    # (Resolves katakana US stocks like クラウドストライク -> CRWD, newly IPO'd JP stocks, etc.)
    if _has_japanese_chars(q) and len(results) < 5:
        yjp_results = await _search_yahoo_jp(q, market=market, limit=limit)
        for item in yjp_results:
            if item.symbol.upper() in seen_symbols:
                continue
            seen_symbols.add(item.symbol.upper())
            results.append(item)
            if len(results) >= limit:
                break

    # 3. Direct ticker candidate if user entered an arbitrary code not yet listed
    direct = normalize_direct_symbol(q, market)
    if direct and direct.upper() not in seen_symbols:
        m_code = detect_market_from_symbol(direct)
        if _matches_market_filter(m_code, market):
            cat = get_catalog_entry(direct)
            m = RAKUTEN_MARKETS.get(m_code, RAKUTEN_MARKETS["US"])
            seen_symbols.add(direct.upper())
            results.append(
                SearchResult(
                    symbol=direct,
                    name=cat["name"] if cat else direct,
                    name_en=cat.get("name_en") if cat else direct,
                    market=m_code,
                    market_label=cat["market_label"] if cat else m["label"],
                    rakuten_category=m["rakuten_category"],
                    flag=m["flag"],
                    sector=cat.get("sector") if cat else None,
                    source="direct",
                )
            )

    # 4. Live Yahoo Finance global search (best for English names & US/HK/ASEAN tickers)
    if not _has_japanese_chars(q) and len(results) < limit:
        yf_results = await _search_yahoo_finance(q, market=market, limit=limit)
        for item in yf_results:
            if item.symbol.upper() in seen_symbols:
                continue
            seen_symbols.add(item.symbol.upper())
            results.append(item)
            if len(results) >= limit:
                break

    return results[:limit]


async def resolve_query_to_symbol(query: str, market: str = "ALL") -> tuple[str, Optional[Dict[str, Any]]]:
    """Resolve any company name (Japanese or English) or ticker code to a canonical Yahoo Finance symbol."""
    q = unicodedata.normalize("NFKC", query or "").strip()
    if not q:
        raise ValueError("銘柄コードまたは会社名を入力してください。")

    # Direct exact catalog/JPX match first
    entry = get_catalog_entry(q.upper())
    if entry:
        return entry["symbol"], entry

    # Direct ticker normalization check (e.g., 9301 -> 9301.T, 215A -> 215A.T, NVDA -> NVDA)
    direct = normalize_direct_symbol(q, market)
    if direct:
        entry = get_catalog_entry(direct)
        if entry:
            return direct, entry
        if re.match(r"^[A-Za-z0-9\-\.]+$", q):
            return direct, None

    # Search across all 4 layers (catalog -> 4,450 JPX master -> Yahoo JP -> Yahoo Global)
    matches = await search_stocks(q, market=market, limit=5)
    if matches:
        best = matches[0]
        entry = get_catalog_entry(best.symbol)
        return best.symbol, entry or best.model_dump()

    raise ValueError(f"「{q}」に一致する銘柄が見つかりませんでした。銘柄コード（例: 9301 / 7203.T / NVDA / 0700.HK）でもお試しください。")
