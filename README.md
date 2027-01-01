# ADA-stake-palkkiot verotietoja varten

Hakee Cardano-stake-osoitteen palkkiot ja kokoaa niistä vuosittaisen aineiston.

## Ennen ajoa

1. Kopioi `asetukset.example.json` nimellä `asetukset.json`:
   ```bat
   copy asetukset.example.json asetukset.json
   ```
2. Avaa `asetukset.json` ja korvaa `stake_address` omalla Cardano stake -osoitteellasi (alkaa `stake1...`).

**Huom:** `asetukset.json` on `.gitignore`-tiedostossa eikä sitä viedä GitHubiin, joten avain pysyy salassa.

## Ajo

Kaksoisklikkaa `hae.bat` tai aja projektikansiossa:

```bat
py -3 hae_palkkiot.py
```

Vain yksi verovuosi:

```bat
py -3 hae_palkkiot.py --vuosi 2027
```

Komentoriviltä saman voi ajaa myös näin:

```bat
hae.bat --vuosi 2027
```

Toinen osoite yhdelle ajokerralle, asetustiedostoa muuttamatta:

```bat
py -3 hae_palkkiot.py --stake-address stake1...
```

Ohjelma ei tarvitse erillisiä kirjastoja. Python 3 riittää. Stake-osoitetta ei vaihdeta, kun haetaan uutta vuotta.

## Vuoden 2027 tiedot

Aja ohjelma uudestaan, kun vuoden 2027 palkkioita on ehtinyt kertyä. Komento kirjoittaa vain sen verovuoden:

```bat
py -3 hae_palkkiot.py --vuosi 2027
```

Tulokset tulevat tiedostoihin `tuloste/palkkiot-2027.csv`, `tuloste/vuosiyhteenveto-2027.csv` ja `tuloste/yhteenveto-2027.txt`.

Ilman `--vuosi`-rajausta ajo hakee koko historian ja jakaa sen vuosille. Vuoden 2026 luvut tulevat silloin mukana tarkistukseksi.

Ensimmäinen vuoden 2027 palkkio tulee nostettavaksi noin 4.1.2027. Sitä ennen rajaus ei löydä rivejä. Koko verovuoden lopulliset luvut saat, kun ajat ohjelman vielä kerran tammikuun 2028 alussa: joulukuun viimeinen palkkio kirjautuu vasta, kun se on nostettavissa.

Myöhempi vuosi haetaan samalla tavalla, esimerkiksi `--vuosi 2028`.

## Tulosteet

Kansioon `tuloste/` syntyy kolme tiedostoa:

- `palkkiot.csv` — jokainen palkkio omalla rivillään
- `vuosiyhteenveto.csv` — ADA- ja eurosumma verovuosittain
- `yhteenveto.txt` — sama yhteenveto luettavana tekstinä

Kun ajat komennon `--vuosi 2027`, tiedostonimen perään tulee vuosi: `palkkiot-2027.csv`, `vuosiyhteenveto-2027.csv` ja `yhteenveto-2027.txt`.

CSV käyttää puolipistettä ja pilkkua desimaalierottimena, jotta suomalainen Excel avaa sen suoraan.

## Miten luvut on laskettu

Palkkiot tulevat Koios-rajapinnasta, joka lukee Cardano-pääketjun julkista tilikirjaa. Summa tarkistetaan saman osoitteen `rewards`-kenttää vasten.

Saantihetki on spendable-epookin alku, eli hetki jolloin palkkio on nostettavissa. Epookki vaihtuu klo 21.44 UTC. Kesäaikaan se on Suomessa jo seuraava kalenteripäivä, joten verovuosi otetaan Suomen ajasta.

Euroarvo on Binance-pörssin ADA/EUR-päiväkynttilän päätöskurssi siltä UTC-vuorokaudelta, jonka aikana palkkio tuli nostettavaksi. Jos Binance ei vastaa, käytetään Krakenin ADA/EUR-päätöskurssia. Jokainen palkkio pyöristetään senttiin, ja vuosittaiset eurot ovat näiden senttien summa.

Poolitalletuksen palautus ei ole palkkiotuloa, eikä sitä lasketa vuosiyhteenvetoon.

Sama saantihetken euroarvo on myöhemmin, jos ADA luovutetaan, kyseisen erän hankintameno. Jo nostetut palkkiot pysyvät historiassa: nosto ei siirrä tuloa nostovuodelle.

Aineisto on ilmoittamisen pohja. Voimassa oleva ohje kannattaa tarkistaa Verohallinnolta, koska kryptotulon ilmoittaminen voi tarkentua.
