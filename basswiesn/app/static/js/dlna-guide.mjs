// The guide stays usable before enabling the library and when a server is offline.
const copy = {
  "de": {
    title: "DLNA einrichten und testen",
    steps: [
      "Aktiviere auf dem NAS oder Raspberry Pi einen DLNA-Medienserver und lass ihn deinen Musikordner einlesen. Eine reine Dateifreigabe reicht nicht.",
      "Schalte hier die Musikbibliothek ein und suche nach Servern (IPv4). Alternativ: Gib die HTTP-Adresse der Gerätebeschreibung mit lokaler IP ein, nicht die NAS-Startseite.",
      "Prüfe die Adresse, verbinde den Server und öffne einen Ordner. Wähle bei einer MP3 „Zur Senderliste hinzufügen“. Gespeichert wird nur ein Link. Die Datei und die Presettasten bleiben unverändert.",
      "Wähle unter „Sender“ den Titel und das Radio. Prüfe die Lautstärke und starte die Wiedergabe."
    ],
    troubleshooting: "Server fehlt oder kein Ton?",
    network: "Lass den Server eingeschaltet. Prüfe im Heimnetz die Gastnetz-Trennung, die Suche (SSDP, UDP 1900) und ob das Radio die LAN-Adresse von BASSWIESN erreicht. Keine Internetfreigabe nötig.",
    audio: "Teste zuerst Stereo-MP3 mit 44,1 oder 48 kHz. Bei FLAC und WAV zunächst 16 Bit verwenden. BASSWIESN wandelt das Audio nicht um."
  },
  "en": {
    title: "Set up and test DLNA",
    steps: [
      "Enable a DLNA media server on your NAS or Raspberry Pi and let it index your music folder. A file share alone is not enough.",
      "Enable the library here and search for servers (IPv4). Alternatively, enter the HTTP device description URL with a local IP, not the NAS home page.",
      "Check the address, connect, open a folder and add an MP3 to Stations. This saves a link, not a file or a radio preset.",
      "In Stations, select the track and radio. Check the volume and start playback."
    ],
    troubleshooting: "Missing server or no sound?",
    network: "Keep the server awake. Check guest network isolation, discovery (SSDP, UDP 1900) and whether the radio can reach the BASSWIESN LAN address. No internet port forwarding is needed.",
    audio: "First try a stereo MP3 at 44.1 or 48 kHz. For FLAC and WAV start with 16-bit audio. BASSWIESN does not convert the audio."
  },
  "fr": {
    title: "Configurer et tester le DLNA",
    steps: [
      "Activez un serveur multimédia DLNA sur le NAS ou le Raspberry Pi et laissez-le indexer votre dossier de musique. Un simple partage de fichiers ne suffit pas.",
      "Activez ici la bibliothèque et recherchez les serveurs (IPv4). Vous pouvez aussi saisir l’URL HTTP de description de l’appareil avec son IP locale, pas la page d’accueil du NAS.",
      "Vérifiez l’adresse, connectez le serveur, ouvrez un dossier et ajoutez un MP3 aux stations. Seul un lien est enregistré, sans copier le fichier ni modifier les préréglages.",
      "Dans les stations, sélectionnez le morceau et la radio. Vérifiez le volume et lancez la lecture."
    ],
    troubleshooting: "Serveur introuvable ou aucun son ?",
    network: "Gardez le serveur actif. Vérifiez l’isolation du réseau invité, la découverte (SSDP, UDP 1900) et l’accès de la radio à l’adresse LAN de BASSWIESN. Inutile d’ouvrir des ports sur Internet.",
    audio: "Essayez d’abord un MP3 stéréo à 44,1 ou 48 kHz. Pour FLAC et WAV, commencez en 16 bits. BASSWIESN ne convertit pas l’audio."
  },
  "es": {
    title: "Configurar y probar DLNA",
    steps: [
      "Activa un servidor multimedia DLNA en el NAS o la Raspberry Pi y deja que indexe tu carpeta de música. No basta con compartir archivos.",
      "Activa la biblioteca aquí y busca servidores (IPv4). También puedes introducir la URL HTTP de descripción del dispositivo con su IP local, no la página de inicio del NAS.",
      "Comprueba la dirección, conecta el servidor, abre una carpeta y añade un MP3 a las emisoras. Solo se guarda un enlace, sin copiar el archivo ni cambiar los preajustes.",
      "En la lista de emisoras, elige la pista y la radio. Comprueba el volumen e inicia la reproducción."
    ],
    troubleshooting: "¿Falta el servidor o no hay sonido?",
    network: "Mantén el servidor activo. Comprueba el aislamiento de la red de invitados, la detección (SSDP, UDP 1900) y si la radio accede a la dirección LAN de BASSWIESN. No hace falta abrir puertos a Internet.",
    audio: "Prueba primero un MP3 estéreo a 44,1 o 48 kHz. Para FLAC y WAV empieza con 16 bits. BASSWIESN no convierte el audio."
  },
  "it": {
    title: "Configurare e provare DLNA",
    steps: [
      "Attiva un server multimediale DLNA sul NAS o sul Raspberry Pi e attendi l’indicizzazione della cartella musicale. La sola condivisione dei file non basta.",
      "Abilita qui la libreria e cerca i server (IPv4). In alternativa, inserisci l’URL HTTP della descrizione del dispositivo con l’IP locale, non la pagina iniziale del NAS.",
      "Verifica l’indirizzo, connetti il server, apri una cartella e aggiungi un MP3 alle stazioni. Si salva solo un collegamento, senza copiare il file né modificare i preset.",
      "Nelle stazioni seleziona il brano e la radio. Controlla il volume e avvia la riproduzione."
    ],
    troubleshooting: "Server assente o audio mancante?",
    network: "Mantieni attivo il server. Controlla l’isolamento della rete ospiti, il rilevamento (SSDP, UDP 1900) e se la radio raggiunge l’indirizzo LAN di BASSWIESN. Non occorre aprire porte su Internet.",
    audio: "Prova prima un MP3 stereo a 44,1 o 48 kHz. Per FLAC e WAV inizia con 16 bit. BASSWIESN non converte l’audio."
  },
  "pt": {
    title: "Configurar e testar o DLNA",
    steps: [
      "Ative um servidor multimédia DLNA no NAS ou Raspberry Pi e aguarde a indexação da pasta de música. Só partilhar ficheiros não basta.",
      "Ative aqui a biblioteca e procure servidores (IPv4). Em alternativa, introduza o URL HTTP da descrição do dispositivo com o IP local, não a página inicial do NAS.",
      "Verifique o endereço, ligue o servidor, abra uma pasta e adicione um MP3 às estações. Só é guardada uma ligação, sem copiar o ficheiro nem alterar os botões da rádio.",
      "Nas estações, escolha a faixa e o rádio. Verifique o volume e inicie a reprodução."
    ],
    troubleshooting: "Servidor em falta ou sem som?",
    network: "Mantenha o servidor ativo. Verifique o isolamento da rede de convidados, a deteção (SSDP, UDP 1900) e se o rádio chega ao endereço LAN do BASSWIESN. Não precisa de abrir portas para a Internet.",
    audio: "Experimente primeiro um MP3 estéreo a 44,1 ou 48 kHz. Para FLAC e WAV comece com 16 bits. O BASSWIESN não converte o áudio."
  },
  "nl": {
    title: "DLNA instellen en testen",
    steps: [
      "Schakel een DLNA-mediaserver in op je NAS of Raspberry Pi en laat de muziekmap indexeren. Alleen bestanden delen is niet genoeg.",
      "Schakel hier de bibliotheek in en zoek naar servers (IPv4). Je kunt ook de HTTP-URL van de apparaatbeschrijving met het lokale IP-adres invoeren, niet de startpagina van de NAS.",
      "Controleer het adres, maak verbinding, open een map en voeg een MP3 toe aan de zenders. Alleen een link wordt opgeslagen. Het bestand en de voorkeuzetoetsen blijven ongewijzigd.",
      "Kies bij de zenders het nummer en de radio. Controleer het volume en start de weergave."
    ],
    troubleshooting: "Geen server of geen geluid?",
    network: "Houd de server actief. Controleer de isolatie van het gastnetwerk, de detectie (SSDP, UDP 1900) en of de radio het LAN-adres van BASSWIESN kan bereiken. Open geen poorten naar internet.",
    audio: "Probeer eerst een stereo-MP3 op 44,1 of 48 kHz. Begin met 16 bits voor FLAC en WAV. BASSWIESN zet de audio niet om."
  },
  "da": {
    title: "Opsæt og test DLNA",
    steps: [
      "Aktivér en DLNA-medieserver på din NAS eller Raspberry Pi, og lad den indeksere musikmappen. Fildeling alene er ikke nok.",
      "Aktivér biblioteket her, og søg efter servere (IPv4). Du kan også angive HTTP-adressen til enhedsbeskrivelsen med den lokale IP, ikke NAS’ens startside.",
      "Kontrollér adressen, opret forbindelse, åbn en mappe, og føj en MP3 til stationerne. Kun et link gemmes. Filen kopieres ikke, og radioknapperne ændres ikke.",
      "Vælg nummer og radio under stationer. Kontrollér lydstyrken, og start afspilningen."
    ],
    troubleshooting: "Ingen server eller ingen lyd?",
    network: "Hold serveren vågen. Tjek gæstenetværkets isolering, søgning (SSDP, UDP 1900), og om radioen kan nå BASSWIESNs LAN-adresse. Ingen porte skal åbnes mod internettet.",
    audio: "Prøv først en stereo-MP3 ved 44,1 eller 48 kHz. Start med 16 bit for FLAC og WAV. BASSWIESN konverterer ikke lyden."
  },
  "sv": {
    title: "Ställ in och testa DLNA",
    steps: [
      "Aktivera en DLNA-medieserver på din NAS eller Raspberry Pi och låt den indexera musikmappen. Enbart fildelning räcker inte.",
      "Aktivera biblioteket här och sök efter servrar (IPv4). Du kan också ange HTTP-adressen till enhetsbeskrivningen med lokal IP, inte NAS-enhetens startsida.",
      "Kontrollera adressen, anslut till servern, öppna en mapp och lägg till en MP3 bland stationerna. Bara en länk sparas, utan att filen kopieras eller radions snabbval ändras.",
      "Välj spår och radio bland stationerna. Kontrollera volymen och starta uppspelningen."
    ],
    troubleshooting: "Ingen server eller inget ljud?",
    network: "Håll servern aktiv. Kontrollera gästnätets isolering, sökningen (SSDP, UDP 1900) och att radion når BASSWIESNs LAN-adress. Öppna inga portar mot internet.",
    audio: "Prova först en stereo-MP3 på 44,1 eller 48 kHz. Börja med 16 bitar för FLAC och WAV. BASSWIESN konverterar inte ljudet."
  },
  "no": {
    title: "Konfigurer og test DLNA",
    steps: [
      "Aktiver en DLNA-medieserver på NAS-en eller Raspberry Pi, og la den indeksere musikkmappen. Fildeling alene er ikke nok.",
      "Aktiver biblioteket her og søk etter servere (IPv4). Du kan også skrive inn HTTP-adressen til enhetsbeskrivelsen med lokal IP, ikke startsiden til NAS-en.",
      "Kontroller adressen, koble til serveren, åpne en mappe og legg til en MP3 blant stasjonene. Bare en lenke lagres. Filen kopieres ikke, og radioens hurtigvalg endres ikke.",
      "Velg spor og radio under stasjoner. Kontroller volumet og start avspillingen."
    ],
    troubleshooting: "Ingen server eller ingen lyd?",
    network: "Hold serveren våken. Sjekk isolering av gjestenettet, søk (SSDP, UDP 1900) og om radioen når LAN-adressen til BASSWIESN. Ikke åpne porter mot internett.",
    audio: "Prøv først en stereo-MP3 på 44,1 eller 48 kHz. Start med 16 bit for FLAC og WAV. BASSWIESN konverterer ikke lyden."
  },
  "fi": {
    title: "DLNA:n käyttöönotto ja testaus",
    steps: [
      "Ota DLNA-mediapalvelin käyttöön NAS-laitteessa tai Raspberry Pi:ssä ja anna sen indeksoida musiikkikansio. Pelkkä tiedostojen jako ei riitä.",
      "Ota kirjasto käyttöön täällä ja etsi palvelimia (IPv4). Voit myös syöttää laitekuvauksen HTTP-osoitteen paikallisella IP-osoitteella. Älä käytä NAS-laitteen etusivua.",
      "Tarkista osoite, yhdistä palvelimeen, avaa kansio ja lisää MP3 asemaluetteloon. Vain linkki tallennetaan. Tiedostoa ei kopioida eikä radion pikavalintoja muuteta.",
      "Valitse kappale ja radio asemaluettelosta. Tarkista äänenvoimakkuus ja aloita toisto."
    ],
    troubleshooting: "Palvelinta ei löydy tai ääntä ei kuulu?",
    network: "Pidä palvelin päällä. Tarkista vierasverkon eristys, haku (SSDP, UDP 1900) ja radion yhteys BASSWIESNin LAN-osoitteeseen. Portteja ei tarvitse avata internetiin.",
    audio: "Kokeile ensin stereo-MP3:a (44,1 tai 48 kHz). Aloita FLAC- ja WAV-tiedostoissa 16 bitistä. BASSWIESN ei muunna ääntä."
  },
  "pl": {
    title: "Konfiguracja i test DLNA",
    steps: [
      "Włącz serwer multimediów DLNA na NAS lub Raspberry Pi i poczekaj na zindeksowanie folderu z muzyką. Samo udostępnianie plików nie wystarczy.",
      "Włącz tutaj bibliotekę i wyszukaj serwery (IPv4). Możesz też podać adres HTTP opisu urządzenia z lokalnym IP zamiast strony głównej NAS.",
      "Sprawdź adres, połącz się z serwerem, otwórz folder i dodaj MP3 do stacji. Zapisywany jest tylko link, bez kopiowania pliku i zmiany przycisków radia.",
      "Na liście stacji wybierz utwór i radio. Sprawdź głośność i rozpocznij odtwarzanie."
    ],
    troubleshooting: "Brak serwera lub dźwięku?",
    network: "Nie usypiaj serwera. Sprawdź izolację sieci gościnnej, wykrywanie (SSDP, UDP 1900) i dostęp radia do adresu LAN BASSWIESN. Nie otwieraj portów na internet.",
    audio: "Najpierw wypróbuj MP3 stereo 44,1 lub 48 kHz. Dla FLAC i WAV zacznij od 16 bitów. BASSWIESN nie konwertuje dźwięku."
  },
  "cs": {
    title: "Nastavení a test DLNA",
    steps: [
      "Na NAS nebo Raspberry Pi zapněte mediální server DLNA a nechte ho indexovat složku s hudbou. Samotné sdílení souborů nestačí.",
      "Zde zapněte knihovnu a vyhledejte servery (IPv4). Můžete také zadat HTTP adresu popisu zařízení s místní IP adresou, nikoli domovskou stránku NAS.",
      "Ověřte adresu, připojte server, otevřete složku a přidejte MP3 mezi stanice. Uloží se pouze odkaz, soubor se nekopíruje a předvolby rádia se nemění.",
      "V seznamu stanic vyberte skladbu a rádio. Zkontrolujte hlasitost a spusťte přehrávání."
    ],
    troubleshooting: "Chybí server nebo zvuk?",
    network: "Nenechte server usnout. Zkontrolujte izolaci sítě pro hosty, vyhledávání (SSDP, UDP 1900) a přístup rádia k LAN adrese BASSWIESN. Není třeba otevírat porty do internetu.",
    audio: "Nejprve zkuste stereo MP3 s 44,1 nebo 48 kHz. U FLAC a WAV začněte s 16 bity. BASSWIESN zvuk nepřevádí."
  },
  "sk": {
    title: "Nastavenie a test DLNA",
    steps: [
      "Na NAS alebo Raspberry Pi zapnite mediálny server DLNA a nechajte ho indexovať priečinok s hudbou. Samotné zdieľanie súborov nestačí.",
      "Tu zapnite knižnicu a vyhľadajte servery (IPv4). Môžete zadať aj HTTP adresu popisu zariadenia s miestnou IP adresou, nie domovskú stránku NAS.",
      "Overte adresu, pripojte server, otvorte priečinok a pridajte MP3 medzi stanice. Uloží sa iba odkaz, súbor sa nekopíruje a predvoľby rádia sa nemenia.",
      "V zozname staníc vyberte skladbu a rádio. Skontrolujte hlasitosť a spustite prehrávanie."
    ],
    troubleshooting: "Chýba server alebo zvuk?",
    network: "Nenechajte server uspať. Skontrolujte izoláciu siete pre hostí, vyhľadávanie (SSDP, UDP 1900) a prístup rádia na LAN adresu BASSWIESN. Netreba otvárať porty do internetu.",
    audio: "Najprv skúste stereo MP3 so 44,1 alebo 48 kHz. Pri FLAC a WAV začnite so 16 bitmi. BASSWIESN zvuk nekonvertuje."
  },
  "hu": {
    title: "A DLNA beállítása és kipróbálása",
    steps: [
      "Kapcsold be a DLNA-médiakiszolgálót a NAS-on vagy a Raspberry Pi-n, és várd meg a zenemappa indexelését. A fájlmegosztás önmagában nem elég.",
      "Itt engedélyezd a médiatárat, és keress kiszolgálókat (IPv4). Az eszközleírás HTTP-címét is megadhatod a helyi IP-címmel, de ne a NAS kezdőlapját.",
      "Ellenőrizd a címet, csatlakozz a kiszolgálóhoz, nyiss meg egy mappát, és adj hozzá egy MP3-at az állomásokhoz. Csak egy linket mentünk, a fájlt nem másoljuk át, a rádió gombjai nem változnak.",
      "Az állomások között válassz zeneszámot és rádiót. Ellenőrizd a hangerőt, és indítsd el a lejátszást."
    ],
    troubleshooting: "Nincs kiszolgáló vagy hang?",
    network: "Ne hagyd elaludni a kiszolgálót. Ellenőrizd a vendéghálózat elkülönítését, a keresést (SSDP, UDP 1900), és hogy a rádió eléri-e a BASSWIESN LAN-címét. Ne nyiss portot az internet felé.",
    audio: "Először sztereó MP3-at próbálj ki 44,1 vagy 48 kHz-en. FLAC és WAV esetén kezdj 16 bittel. A BASSWIESN nem alakítja át a hangot."
  },
  "ro": {
    title: "Configurare și testare DLNA",
    steps: [
      "Activează un server media DLNA pe NAS sau Raspberry Pi și lasă-l să indexeze dosarul de muzică. Simpla partajare a fișierelor nu este suficientă.",
      "Activează biblioteca aici și caută servere (IPv4). Poți introduce și adresa HTTP a descrierii dispozitivului cu IP-ul local, nu pagina principală a NAS-ului.",
      "Verifică adresa, conectează serverul, deschide un dosar și adaugă un MP3 la posturi. Se salvează doar un link, fără a copia fișierul sau a modifica presetările radioului.",
      "În lista de posturi, alege piesa și radioul. Verifică volumul și pornește redarea."
    ],
    troubleshooting: "Lipsește serverul sau sunetul?",
    network: "Ține serverul activ. Verifică izolarea rețelei pentru oaspeți, detectarea (SSDP, UDP 1900) și accesul radioului la adresa LAN a BASSWIESN. Nu deschide porturi către internet.",
    audio: "Încearcă mai întâi un MP3 stereo la 44,1 sau 48 kHz. Pentru FLAC și WAV începe cu 16 biți. BASSWIESN nu convertește sunetul."
  },
  "bg": {
    title: "Настройка и тест на DLNA",
    steps: [
      "Включете DLNA медиен сървър на NAS или Raspberry Pi и изчакайте да индексира папката с музика. Само споделяне на файлове не е достатъчно.",
      "Активирайте библиотеката тук и потърсете сървъри (IPv4). Може да въведете и HTTP адреса на описанието на устройството с локалния IP, а не началната страница на NAS.",
      "Проверете адреса, свържете сървъра, отворете папка и добавете MP3 към станциите. Запазва се само връзка, без копиране на файла или промяна на бутоните на радиото.",
      "При станциите изберете песен и радио. Проверете силата на звука и пуснете песента."
    ],
    troubleshooting: "Липсва сървър или звук?",
    network: "Не оставяйте сървъра да заспива. Проверете изолацията на мрежата за гости, откриването (SSDP, UDP 1900) и достъпа на радиото до LAN адреса на BASSWIESN. Не отваряйте портове към интернет.",
    audio: "Първо пробвайте стерео MP3 с 44,1 или 48 kHz. За FLAC и WAV започнете с 16 бита. BASSWIESN не преобразува звука."
  },
  "hr": {
    title: "Postavljanje i provjera DLNA",
    steps: [
      "Uključite DLNA medijski poslužitelj na NAS-u ili uređaju Raspberry Pi i pričekajte da indeksira mapu s glazbom. Samo dijeljenje datoteka nije dovoljno.",
      "Ovdje uključite biblioteku i potražite poslužitelje (IPv4). Možete unijeti i HTTP adresu opisa uređaja s lokalnom IP adresom, ne početnu stranicu NAS-a.",
      "Provjerite adresu, povežite poslužitelj, otvorite mapu i dodajte MP3 među postaje. Sprema se samo poveznica, bez kopiranja datoteke ili mijenjanja postavki tipki radija.",
      "Na popisu postaja odaberite pjesmu i radio. Provjerite glasnoću pa pokrenite reprodukciju."
    ],
    troubleshooting: "Nema poslužitelja ili zvuka?",
    network: "Neka poslužitelj ostane aktivan. Provjerite izolaciju mreže za goste, otkrivanje (SSDP, UDP 1900) i može li radio pristupiti LAN adresi BASSWIESN-a. Nemojte otvarati portove prema internetu.",
    audio: "Prvo isprobajte stereo MP3 na 44,1 ili 48 kHz. Za FLAC i WAV počnite sa 16 bita. BASSWIESN ne pretvara zvuk."
  },
  "sl": {
    title: "Nastavitev in preizkus DLNA",
    steps: [
      "Na NAS-u ali napravi Raspberry Pi omogočite predstavnostni strežnik DLNA in počakajte na indeksiranje mape z glasbo. Skupna raba datotek sama ne zadošča.",
      "Tukaj vklopite knjižnico in poiščite strežnike (IPv4). Vnesete lahko tudi naslov HTTP opisa naprave z lokalnim naslovom IP in ne začetne strani NAS-a.",
      "Preverite naslov, povežite strežnik, odprite mapo in dodajte MP3 med postaje. Shrani se le povezava, brez kopiranja datoteke ali sprememb tipk na radiu.",
      "Med postajami izberite skladbo in radio. Preverite glasnost in začnite predvajanje."
    ],
    troubleshooting: "Ni strežnika ali zvoka?",
    network: "Strežnik naj ostane dejaven. Preverite izolacijo omrežja za goste, odkrivanje (SSDP, UDP 1900) in dostop radia do naslova LAN za BASSWIESN. Ne odpirajte vrat proti internetu.",
    audio: "Najprej poskusite s stereo MP3 pri 44,1 ali 48 kHz. Za FLAC in WAV začnite s 16 biti. BASSWIESN zvoka ne pretvarja."
  },
  "el": {
    title: "Ρύθμιση και δοκιμή DLNA",
    steps: [
      "Ενεργοποιήστε έναν διακομιστή πολυμέσων DLNA στο NAS ή στο Raspberry Pi και περιμένετε να καταχωρίσει τη μουσική σας. Η απλή κοινή χρήση αρχείων δεν αρκεί.",
      "Ενεργοποιήστε εδώ τη βιβλιοθήκη και αναζητήστε διακομιστές (IPv4). Εναλλακτικά, εισαγάγετε τη διεύθυνση HTTP της περιγραφής συσκευής με την τοπική IP, όχι την αρχική σελίδα του NAS.",
      "Ελέγξτε τη διεύθυνση, συνδεθείτε, ανοίξτε έναν φάκελο και προσθέστε ένα MP3 στους σταθμούς. Αποθηκεύεται μόνο σύνδεσμος, χωρίς αντιγραφή ή αλλαγή των πλήκτρων του ραδιοφώνου.",
      "Στους σταθμούς επιλέξτε κομμάτι και ραδιόφωνο. Ελέγξτε την ένταση και ξεκινήστε την αναπαραγωγή."
    ],
    troubleshooting: "Δεν βρίσκετε διακομιστή ή δεν ακούτε ήχο;",
    network: "Διατηρήστε τον διακομιστή ενεργό. Ελέγξτε την απομόνωση του δικτύου επισκεπτών, τον εντοπισμό (SSDP, UDP 1900) και την πρόσβαση του ραδιοφώνου στη διεύθυνση LAN του BASSWIESN. Μην ανοίγετε θύρες προς το διαδίκτυο.",
    audio: "Δοκιμάστε πρώτα στερεοφωνικό MP3 στα 44,1 ή 48 kHz. Για FLAC και WAV ξεκινήστε με 16 bit. Το BASSWIESN δεν μετατρέπει τον ήχο."
  },
  "tr": {
    title: "DLNA kurulumu ve testi",
    steps: [
      "NAS veya Raspberry Pi üzerinde bir DLNA medya sunucusunu etkinleştirin ve müzik klasörünü dizine eklemesini bekleyin. Dosya paylaşımı tek başına yeterli değildir.",
      "Burada kitaplığı etkinleştirin ve sunucuları arayın (IPv4). Alternatif olarak NAS ana sayfasını değil, yerel IP ile cihaz açıklamasının HTTP adresini girin.",
      "Adresi doğrulayın, sunucuya bağlanın, bir klasör açın ve istasyonlara bir MP3 ekleyin. Yalnızca bağlantı kaydedilir. Dosya kopyalanmaz ve radyo tuşları değişmez.",
      "İstasyonlardan parçayı ve radyoyu seçin. Ses düzeyini kontrol edip çalmayı başlatın."
    ],
    troubleshooting: "Sunucu görünmüyor veya ses yok mu?",
    network: "Sunucuyu uyanık tutun. Misafir ağı yalıtımını, keşfi (SSDP, UDP 1900) ve radyonun BASSWIESN LAN adresine erişimini kontrol edin. İnternete port açmanız gerekmez.",
    audio: "Önce 44,1 veya 48 kHz stereo MP3 deneyin. FLAC ve WAV için 16 bit ile başlayın. BASSWIESN sesi dönüştürmez."
  },
  "ru": {
    title: "Настройка и проверка DLNA",
    steps: [
      "Включите медиасервер DLNA на NAS или Raspberry Pi и дождитесь индексации папки с музыкой. Одного общего доступа к файлам недостаточно.",
      "Включите здесь медиатеку и запустите поиск серверов (IPv4). Можно также указать HTTP-адрес описания устройства с локальным IP, а не главную страницу NAS.",
      "Проверьте адрес, подключите сервер, откройте папку и добавьте MP3 к станциям. Сохраняется лишь ссылка, без копирования файла и изменения кнопок радио.",
      "В списке станций выберите трек и радио. Проверьте громкость и начните воспроизведение."
    ],
    troubleshooting: "Нет сервера или звука?",
    network: "Отключите спящий режим сервера. Проверьте изоляцию гостевой сети, обнаружение (SSDP, UDP 1900) и доступ радио к локальному адресу BASSWIESN. Не открывайте порты в интернет.",
    audio: "Сначала попробуйте стерео MP3 с частотой 44,1 или 48 kHz. Для FLAC и WAV начните с 16 бит. BASSWIESN не преобразует звук."
  },
  "uk": {
    title: "Налаштування й перевірка DLNA",
    steps: [
      "Увімкніть медіасервер DLNA на NAS або Raspberry Pi і дочекайтеся індексування папки з музикою. Самого спільного доступу до файлів недостатньо.",
      "Увімкніть тут медіатеку та знайдіть сервери (IPv4). Можна також ввести HTTP-адресу опису пристрою з локальною IP-адресою, а не головну сторінку NAS.",
      "Перевірте адресу, під’єднайте сервер, відкрийте папку та додайте MP3 до станцій. Зберігається лише посилання, без копіювання файлу чи зміни кнопок радіо.",
      "У списку станцій виберіть композицію та радіо. Перевірте гучність і розпочніть відтворення."
    ],
    troubleshooting: "Немає сервера або звуку?",
    network: "Не давайте серверу заснути. Перевірте ізоляцію гостьової мережі, виявлення (SSDP, UDP 1900) і доступ радіо до локальної адреси BASSWIESN. Не відкривайте порти в інтернет.",
    audio: "Спершу спробуйте стерео MP3 із частотою 44,1 або 48 kHz. Для FLAC і WAV почніть із 16 біт. BASSWIESN не перетворює звук."
  },
  "ja": {
    title: "DLNA の設定とテスト",
    steps: [
      "NAS または Raspberry Pi で DLNA メディアサーバーを有効にし、音楽フォルダーの登録が終わるまで待ちます。ファイル共有だけでは利用できません。",
      "ここでライブラリを有効にしてサーバーを検索します（IPv4）。手動の場合は、NAS のトップページではなく、ローカル IP を使った機器記述の HTTP URL を入力します。",
      "アドレスを確認して接続し、フォルダーを開いて MP3 を放送局一覧に追加します。リンクのみ保存され、ファイルのコピーやラジオのプリセットの変更はありません。",
      "放送局一覧で曲とラジオを選び、音量を確認して再生します。"
    ],
    troubleshooting: "サーバーが見つからない、音が出ない場合",
    network: "サーバーのスリープを解除し、ゲストネットワークの分離設定、検索（SSDP、UDP 1900）、ラジオから BASSWIESN の LAN アドレスへの接続を確認します。インターネットへのポート開放は不要です。",
    audio: "まず 44.1 または 48 kHz のステレオ MP3 を試してください。FLAC と WAV は 16 ビットから試します。BASSWIESN は音声を変換しません。"
  },
  "zh": {
    title: "设置并测试 DLNA",
    steps: [
      "在 NAS 或 Raspberry Pi 上启用 DLNA 媒体服务器，等待音乐文件夹索引完成。仅共享文件是不够的。",
      "在此启用媒体库并搜索服务器（IPv4）。也可以输入使用本地 IP 地址的设备描述 HTTP 网址，而不是 NAS 首页。",
      "核对地址，连接服务器，打开文件夹并将 MP3 添加到电台列表。仅保存链接，不复制文件，也不更改收音机预设。",
      "在电台列表中选择曲目和收音机，确认音量后开始播放。"
    ],
    troubleshooting: "找不到服务器或没有声音？",
    network: "保持服务器唤醒。检查访客网络隔离、设备发现（SSDP，UDP 1900），并确保收音机可访问 BASSWIESN 的局域网地址。无需对互联网开放端口。",
    audio: "先试用 44.1 或 48 kHz 的立体声 MP3。FLAC 和 WAV 请先试用 16 位音频。BASSWIESN 不转换音频。"
  },
  "zh-Hant": {
    title: "設定並測試 DLNA",
    steps: [
      "在 NAS 或 Raspberry Pi 上啟用 DLNA 媒體伺服器，等候音樂資料夾建立索引。僅共用檔案並不足夠。",
      "在此啟用媒體庫並搜尋伺服器（IPv4）。也可以輸入使用本機 IP 位址的裝置描述 HTTP 網址，而非 NAS 首頁。",
      "確認位址、連線至伺服器、開啟資料夾，然後將 MP3 加到電台清單。只會儲存連結，不會複製檔案或變更收音機的預設按鍵。",
      "在電台清單中選取曲目和收音機，確認音量後開始播放。"
    ],
    troubleshooting: "找不到伺服器或沒有聲音？",
    network: "請讓伺服器保持喚醒，檢查訪客網路隔離、裝置探索（SSDP，UDP 1900），並確認收音機可連線到 BASSWIESN 的區域網路位址。無須對網際網路開放連接埠。",
    audio: "請先試用 44.1 或 48 kHz 的立體聲 MP3。FLAC 和 WAV 建議先試用 16 位元音訊。BASSWIESN 不會轉換音訊。"
  },
  "ko": {
    title: "DLNA 설정 및 테스트",
    steps: [
      "NAS 또는 Raspberry Pi에서 DLNA 미디어 서버를 켜고 음악 폴더의 색인이 완료될 때까지 기다리세요. 파일 공유만으로는 충분하지 않습니다.",
      "여기서 라이브러리를 켜고 서버를 검색하세요(IPv4). 직접 입력할 때는 NAS 홈페이지가 아닌 로컬 IP를 사용한 장치 설명의 HTTP 주소를 입력하세요.",
      "주소를 확인하고 서버에 연결한 후 폴더를 열어 MP3를 방송국 목록에 추가하세요. 링크만 저장하며 파일을 복사하거나 라디오 프리셋을 바꾸지 않습니다.",
      "방송국 목록에서 곡과 라디오를 고르고 볼륨을 확인한 후 재생하세요."
    ],
    troubleshooting: "서버를 찾지 못하거나 소리가 나지 않나요?",
    network: "서버가 절전 모드에 들어가지 않도록 하세요. 게스트 네트워크 격리, 검색(SSDP, UDP 1900), 라디오에서 BASSWIESN의 LAN 주소에 연결할 수 있는지 확인하세요. 인터넷에 포트를 열 필요는 없습니다.",
    audio: "먼저 44.1 또는 48 kHz 스테레오 MP3를 테스트하세요. FLAC과 WAV는 16비트부터 시작하세요. BASSWIESN은 오디오를 변환하지 않습니다."
  },
  "th": {
    title: "ตั้งค่าและทดสอบ DLNA",
    steps: [
      "เปิดเซิร์ฟเวอร์สื่อ DLNA บน NAS หรือ Raspberry Pi แล้วรอให้สร้างดัชนีโฟลเดอร์เพลง การแชร์ไฟล์อย่างเดียวไม่เพียงพอ",
      "เปิดคลังที่นี่แล้วค้นหาเซิร์ฟเวอร์ (IPv4) หรือป้อน URL แบบ HTTP ของคำอธิบายอุปกรณ์โดยใช้ IP ในเครือข่ายท้องถิ่น ไม่ใช่หน้าแรกของ NAS",
      "ตรวจสอบที่อยู่ เชื่อมต่อเซิร์ฟเวอร์ เปิดโฟลเดอร์ แล้วเพิ่ม MP3 ลงในรายการสถานี ระบบจะบันทึกเพียงลิงก์ ไม่คัดลอกไฟล์หรือเปลี่ยนปุ่มสถานีของวิทยุ",
      "เลือกเพลงและวิทยุจากรายการสถานี ตรวจสอบระดับเสียงแล้วเริ่มเล่น"
    ],
    troubleshooting: "ไม่พบเซิร์ฟเวอร์หรือไม่มีเสียงใช่ไหม",
    network: "อย่าให้เซิร์ฟเวอร์เข้าสู่โหมดพัก ตรวจสอบการแยกเครือข่ายแขก การค้นหา (SSDP, UDP 1900) และการเข้าถึงที่อยู่ LAN ของ BASSWIESN จากวิทยุ ไม่จำเป็นต้องเปิดพอร์ตสู่อินเทอร์เน็ต",
    audio: "เริ่มด้วย MP3 สเตอริโอ 44.1 หรือ 48 kHz สำหรับ FLAC และ WAV ให้ลอง 16 บิตก่อน BASSWIESN ไม่แปลงเสียง"
  }
};

function element(tag, text) {
  const node = document.createElement(tag);
  node.textContent = text;
  return node;
}

const panel = document.getElementById("dlna-guide");
function renderGuide() {
  const lang = document.documentElement.lang;
  const language = Object.hasOwn(copy, lang) ? lang : "en";
  if (panel.lang === language) return;
  const guide = copy[language];
  panel.lang = language;
  // Preserve native open state and keyboard focus across language changes.
  panel.querySelector("summary").textContent = guide.title;
  const body = panel.querySelector("section") ?? document.createElement("section");
  const steps = document.createElement("ol");
  steps.append(...guide.steps.map(step => element("li", step)));
  body.replaceChildren(steps, element("h3", guide.troubleshooting),
    element("p", guide.network), element("p", guide.audio));
  if (!body.parentNode) panel.append(body);
  panel.hidden = false;
}

if (panel) {
  renderGuide();
  new MutationObserver(renderGuide).observe(document.documentElement, {attributeFilter: ["lang"]});
}
