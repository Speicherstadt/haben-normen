# Spiegel der Gesetzestexte für Haben

[gesetze-im-internet.de](https://www.gesetze-im-internet.de/) lässt die Runner von GitHub nicht durch ([Speicherstadt/haben#2329](https://github.com/Speicherstadt/haben/issues/2329)). Der Workflow „Jahreswerte prüfen“ von [Haben](https://github.com/Speicherstadt/haben) braucht die Seiten aber, um Änderungen an den Normen zu bemerken, auf die Haben sich stützt. Ein Job außerhalb der Rechenzentren ruft sie deshalb täglich ab und committet sie hierher ([Speicherstadt/haben#2338](https://github.com/Speicherstadt/haben/issues/2338)).

- `www.gesetze-im-internet.de/…`: die Seiten so, wie die Seite sie ausliefert (ISO-8859-1). Welche, steht in [`scripts/jahreswerte/normen.json`](https://github.com/Speicherstadt/haben/blob/main/scripts/jahreswerte/normen.json), dazu die Sozialversicherungsrechengrößen-Verordnung des laufenden und des nächsten Jahres.
- `stand.json`: Zeitpunkt des Abrufs und je URL Status, Content-Type und Datei, oder der Fehler, wenn die Seite nicht antwortete. Eine Seite ohne Antwort behält ihre letzte Datei.

Die Historie zeigt, wann sich eine Seite geändert hat. Haben liest den Spiegel in `scripts/jahreswerte/spiegel.ts`; ist `stand.json` älter als drei Tage, gelten die Seiten dort als nicht erreichbar.

## Wie der Spiegel entsteht

[`spiegel.py`](spiegel.py) (Python 3, nur Standardbibliothek) liest die URLs aus `normen.json` auf `main` von Haben, ruft die Seiten ohne Weiterleitung ab und committet sie samt `stand.json` in einem Commit über die Git-Data-API von GitHub. Es läuft täglich um 03:40 Uhr als CronJob im Kubernetes-Cluster von Thomas Baumeister, als Kopie dieser Datei: Der Job lädt das Skript nicht von hier. Änderungen deshalb zuerst hier, danach wird die Kopie im Cluster nachgezogen.

Ohne Push zum Ausprobieren: `python3 spiegel.py --nach <ordner>`.

Die Texte sind amtliche Werke (§ 5 UrhG), Quelle ist gesetze-im-internet.de, ein Angebot des Bundesministeriums der Justiz.
