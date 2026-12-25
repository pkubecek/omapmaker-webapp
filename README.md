# OMapMaker

OMapMaker je webová aplikace, která z LiDARových dat automaticky vygeneruje mapu pro orientační běh — jako PNG obrázek i jako GPKG soubor pro import do OpenOrienteeringMapperu.

## Rychlý návod

1. Vyberte oblast na mapě
2. Nahrajte data (stáhněte přímo v appce, nebo nahrajte vlastní)
3. Nastavte parametry zpracování
4. Klikněte na „Generovat mapu"
5. Stáhněte výsledek

---

## 1. Výběr oblasti a získání dat

### Stažení dat přímo v aplikaci (doporučeno)

V mapovém okně použijte nástroj **„Výběr oblasti"** a tažením myší vyznačte, co chcete zmapovat. Nad mapou se objeví panel pro stažení dat.

Vyberte zdrojovou zemi:

- **🇨🇿 Česko** — data se stahují z ČÚZK. Stahování trvá typicky několik desítek sekund.
- **🇵🇱 Polsko** — data se stahují z GUGiK. U větších oblastí může stahování trvat déle.
- Ostatní země (Slovensko, Rakousko, Německo) zatím nejsou podporované — v seznamu jsou označené jako „připravujeme".

Klikněte na **„Stáhnout"**. Po dokončení se data automaticky vloží jako vstup pro zpracování — nic dalšího už není potřeba nastavovat.

### Nebo nahrání vlastních souborů

Pokud máte vlastní LiDAR data, přetáhněte je do levého panelu. Potřebujete dva soubory:

- **DMR** (digitální model terénu / reliéfu) — holá zem bez vegetace a budov
- **DMP** (digitální model povrchu) — terén včetně vegetace, budov apod.

Oba musí být ve formátu **.las** nebo **.laz**. Aplikace nepozná DTM a DSM automaticky, pokud máte data DMR a DMP v jednom souboru, požijte raději výběr oblasti a stažení dat.

---

## 2. Nastavení parametrů mapy

V levém panelu (Nastavení) můžete upravit:

| Parametr | Co dělá |
|---|---|
| **Souřadnicový systém** | Výstupní CRS mapy (výchozí EPSG:5514 pro ČR) |
| **Měřítko** | 1:10 000 nebo 1:15 000 |
| **Formát papíru** | A4/A3 na výšku/šířku, nebo „Extent dat" (mapa přesně podle stažené oblasti) |
| **Interval vrstevnic** | Základní rozestup vrstevnic v metrech (výchozí 5 m). Hlavní vrstevnice se kreslí po 5násobku, pomocné po polovině intervalu |
| **Vyhlazení vrstevnic** | Vyšší hodnota = hladší, ale méně detailní vrstevnice (doporučeno 3–6) |
| **Prohlubně / kupky** | Minimální a maximální průměr a hloubka/výška, aby se odfiltroval šum a zachytily jen skutečné terénní tvary |
| **Magnetická deklinace** | Úhel odklonu severek od severu mapy |
| **Vrstvy** | Zapnutí/vypnutí jednotlivých vrstev — vrstevnice, skály, voda, vegetace, cesty, budovy, ostatní objekty, magnetické severky |
| **ZABAGED®** | Zaškrtávací pole pro vykreslení dat ze ZABAGED® (dostupné jen pro ČR). Zatím se zapíná/vypíná jako celek, bez výběru jednotlivých podvrstev |

U každého parametru najdete nápovědu po najetí na ikonu **„?"**.

---

## 3. Generování mapy

Jakmile máte nahraná/stažená data DTM i DSM, klikněte v pravém panelu na **„▶ Generovat mapu"**.

Zpracování trvá:
- řádově **jednotky minut** pro menší oblasti (do cca 2×2 km)
- déle u větších oblastí — ty se automaticky rozdělí na dlaždice a zpracovávají postupně

Průběh sledujte v pravém panelu — progress bar a log ukazují, v jaké fázi zpracování zrovna je (interpolace terénu, vrstevnice, vegetace, skály, export...).

---

## 4. Doladění hotové mapy

V okně hotové mapy (kliknutí na náhled) je tlačítko **„Doladit mapu“**. Posuvníky mění interval a vyhlazení vrstevnic, výšky vegetace, sklon skal i velikost kupek a prohlubní a mapa se hned překresluje. Počítá se to přímo v prohlížeči.

PNG a GPKG mají původní nastavení, dokud nekliknete na **„Přepočítat PNG a GPKG“**. Měřítko, formát papíru a výběr dat se nastavují jen před generováním.

---

## 5. Stažení výsledků

Po dokončení se v pravém panelu zobrazí náhled mapy. Kliknutím na náhled ho zvětšíte přes celou obrazovku.

K dispozici jsou tři tlačítka ke stažení:

- **↓ Stáhnout PNG s world file** — ZIP s hotovou mapou v tisknutelném rozlišení (600 DPI), s world file (`.pgw`) a se souřadnicovým systémem (`.png.aux.xml`). Po rozbalení nechte soubory pohromadě, mapa se pak v QGIS a dalších GIS programech rovnou zobrazí na správném místě
- **↓ Exportovat GPKG** — vektorová data se stejnými ISOM symboly, které vidíte na PNG, připravená k importu do OpenOrienteering Mapperu
- **↓ Stáhnout CRT soubor** — přiřazovací tabulka symbolů pro OOM; potřebujete ji, abyste GPKG mohli v OOM správně naimportovat s odpovídajícími symboly

### Import do OpenOrienteering Mapperu

1. V OOM založte novou mapu (**Soubor → Nový**) se sadou symbolů, která odpovídá měřítku: **ISOM 2017-2** pro 1:10 000 a 1:15 000, **ISSprOM 2019** pro 1:4 000
2. **Soubor → Import…** → vyberte stažený GPKG soubor a potvrďte souřadnicový systém
3. V okně **Přiřadit nové symboly** klikněte na **Přiřazení symbolů → Otevřít CRT soubor…** a vyberte stažený **.crt** soubor pro stejný klíč (`_10_000` pro ISOM, `_4_000` pro ISSprOM)
4. Potvrďte **OK** — vrstvy se přiřadí ke správným symbolům. První tři řádky (Bod, Linie, Plocha) zůstanou bez náhrady, to je v pořádku

---
#### Ve skalách může výsledek vypadat nějak takto:
<img width="2078" height="1658" alt="Žižkův kopec" src="https://github.com/user-attachments/assets/ced5d0b4-41c7-4eaf-895e-4ee5f7aa6ef6" />
<img width="1111" height="1034" alt="Borný" src="https://github.com/user-attachments/assets/e5ee5dec-aa03-455a-b358-561c0efc9f8c" />

## Tipy

- Pro oblast 3×3 km počítejte s cca 8 minutami zpracování
- Data z ČÚZK jsou zdarma a pokrývají celé území ČR
- Pokud zpracování skončí chybou, zkontrolujte v logu, jestli nejde o příliš velkou oblast nebo chybějící DSM data
- Menší `interval vrstevnic` a vyšší `vyhlazení` obvykle dá hezčí výsledek pro členitější terén; pro rovinatější oblasti stačí hrubší interval

---

## Pro vývoj: lokální testovací prostředí

Potřebujete jen [Docker Desktop](https://www.docker.com/products/docker-desktop/). V kořeni repozitáře spusťte:

```
docker compose up --build
```

- Aplikace: http://localhost:3000
- API a dokumentace: http://localhost:8000/docs

Backend běží ze stejného `backend/Dockerfile` jako produkce na Railway. Změny v `backend/app` a `frontend/src` se projeví hned bez restartu. `--build` je potřeba jen po změně `requirements.txt` nebo `package.json`. Zastavení: `docker compose down`.

Dlaždice z ČÚZK se po stažení zmenší (z cca 370 MB na 5 MB) a uloží do mezipaměti, takže stejná oblast se podruhé nestahuje. Nová data z ČÚZK se poznají podle data ve feedu. Lokálně leží v Docker volume `download_cache`; vyprázdnění: `docker compose down` a pak `docker volume rm omapmaker-webapp_download_cache`.

V produkci je mezipaměť na dočasném disku kontejneru a po každém nasazení začíná prázdná. Má-li nasazení přežít, připojte volume a nastavte `OMAPMAKER_DOWNLOAD_CACHE_DIR` na jeho cestu. Strop určuje `OMAPMAKER_DOWNLOAD_CACHE_MAX_MB` (výchozí 2000), hodnota `off` v `OMAPMAKER_DOWNLOAD_CACHE_DIR` mezipaměť vypne.

Pozor: soubory se symboly (`backend/symbols*.xml`) nejsou do kontejneru namapované. Po jejich změně je potřeba `docker compose up --build`.

### Hlášení chyb a zpětná vazba

Formulář v aplikaci posílá hlášení na `POST /api/feedback` a backend z nich zakládá issues v GitHub repozitáři. Na Railway nastavte proměnné:

- `GITHUB_FEEDBACK_TOKEN`: fine-grained token jen pro tento repozitář s oprávněním *Issues: Read and write*.
- `GITHUB_FEEDBACK_REPO`: volitelné, výchozí `pkubecek/omapmaker-webapp`.

Bez tokenu (třeba lokálně) se hlášení jen uloží jako JSON do `<OMAPMAKER_JOBS_DIR>/feedback/`. Repozitář je veřejný, proto formulář nesbírá e-mail ani jiný kontakt.

### Překlady

Texty rozhraní jsou česky přímo v kódu a anglické překlady jsou v `frontend/src/locales/en.js` (klíčem je český text). V komponentě se text obalí `t('…')` z `useT()`. Chybějící překlad se zobrazí česky a ve vývojovém režimu se vypíše do konzole.

Server posílá průběh a chyby česky a do angličtiny je převádí až frontend funkcí `tServer()` podle `frontend/src/locales/server.json`. `{}` v něm zastupuje proměnnou část hlášky. Když do backendu přidáte novou hlášku, doplňte ji i tam. Na chybějící překlad upozorní test `backend/tests/test_server_messages.py`.

### Novinky ve verzích

Novinky každé verze jsou v `RELEASES` v `frontend/src/components/WhatsNewModal.jsx`, nejnovější verze je první. Při vydání přidejte nový záznam na začátek seznamu a anglické texty do `en.js`. Číslo verze v horní liště se vezme z prvního záznamu. Okno s novinkami se pak každému vracejícímu se uživateli ukáže jednou. Starší verze zůstanou dostupné po kliknutí na číslo verze v horní liště.

Doporučený postup aktualizace: změny dělat ve větvi `dev`, vyzkoušet lokálně a teprve potom sloučit do `main` (ta jde rovnou do produkce).
