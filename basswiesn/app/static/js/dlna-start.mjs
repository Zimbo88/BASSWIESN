// Only this target-bound preflight response proves that no radio was
// contacted. A generic conflict can also follow an actual playback command.
const reasons = ["DLNA_LAB_REQUIRED", "DLNA_DISABLED", "DLNA_REIMPORT_REQUIRED", "DLNA_AUDIO_PROFILE_UNAVAILABLE", "DLNA_MODE_REQUIRED"];

export function dlnaStartRejection(error, deviceId, stationId) {
  const reason = (error?.payload ?? error?.detail)?.detail;
  if (error?.status !== 409 || !deviceId || reason?.device_id !== deviceId
      || !Number.isSafeInteger(reason.station_id) || reason.station_id <= 0
      || String(reason.station_id) !== String(stationId)
      || reason.status !== "BLOCKED" || reason.reconciliation_required !== false
      || reason.radio_contacted !== false || !reasons.includes(reason.code)) return null;
  return reason.code;
}

// LAB / library / reimport / unsupported profile, followed by the shared preflight outcome.
const rows = {
  en: ["This older server requires LAB mode for DLNA.", "Enable the DLNA library under {library}.", "Import this track again from the DLNA library.", "This radio could not play this format in DLNA tests. Choose a 16-bit version instead.", "For DLNA, choose Easy, Standard or LAB in Settings.", "No radio was contacted."],
  de: ["Dieser ältere Server erfordert für DLNA den LAB-Modus.", "Aktiviere die DLNA-Bibliothek unter {library}.", "Importiere diesen Titel erneut aus der DLNA-Bibliothek.", "Dieses Radio konnte das Format beim DLNA-Test nicht abspielen. Wähle stattdessen eine 16-Bit-Version.", "Wähle für DLNA in den Einstellungen Easy, Standard oder LAB.", "Kein Radio wurde kontaktiert."],
  fr: ["Passez en mode LAB pour lire les titres DLNA.", "Activez la bibliothèque DLNA dans {library}.", "Importez à nouveau ce titre depuis la bibliothèque DLNA.", "Lors des tests DLNA, cette radio n’a pas pu lire ce format. Choisissez plutôt une version 16 bits.", "Pour DLNA, choisissez Easy, Standard ou LAB dans les paramètres.", "Aucune radio n’a été contactée."],
  es: ["Cambia al modo LAB para reproducir pistas DLNA.", "Activa la biblioteca DLNA en {library}.", "Vuelve a importar esta pista desde la biblioteca DLNA.", "Esta radio no pudo reproducir este formato en las pruebas DLNA. Elige una versión de 16 bits.", "Para DLNA, elige Easy, Standard o LAB en los ajustes.", "No se contactó con ninguna radio."],
  it: ["Passa alla modalità LAB per riprodurre i brani DLNA.", "Attiva la libreria DLNA in {library}.", "Importa di nuovo questo brano dalla libreria DLNA.", "Durante i test DLNA questa radio non ha riprodotto il formato. Scegli una versione a 16 bit.", "Per DLNA, scegli Easy, Standard o LAB nelle impostazioni.", "Nessuna radio è stata contattata."],
  pt: ["Mude para o modo LAB para reproduzir faixas DLNA.", "Ative a biblioteca DLNA em {library}.", "Importe novamente esta faixa da biblioteca DLNA.", "Nos testes DLNA, este rádio não conseguiu reproduzir este formato. Escolha uma versão de 16 bits.", "Para DLNA, escolha Easy, Standard ou LAB nas definições.", "Nenhum rádio foi contactado."],
  nl: ["Schakel over naar de LAB-modus voor DLNA-weergave.", "Schakel de DLNA-bibliotheek in onder {library}.", "Importeer dit nummer opnieuw uit de DLNA-bibliotheek.", "Deze radio kon dit formaat tijdens de DLNA-tests niet afspelen. Kies een 16-bits versie.", "Kies voor DLNA Easy, Standard of LAB in de instellingen.", "Er is geen contact met een radio gemaakt."],
  da: ["Skift til LAB-tilstand for at afspille DLNA-numre.", "Aktivér DLNA-biblioteket under {library}.", "Importér dette nummer igen fra DLNA-biblioteket.", "Denne radio kunne ikke afspille formatet i DLNA-testene. Vælg en 16-bit version i stedet.", "Vælg Easy, Standard eller LAB i indstillingerne for at bruge DLNA.", "Ingen radio blev kontaktet."],
  sv: ["Byt till LAB-läge för att spela upp DLNA-spår.", "Aktivera DLNA-biblioteket under {library}.", "Importera det här spåret igen från DLNA-biblioteket.", "Den här radion kunde inte spela upp formatet i DLNA-testerna. Välj en 16-bitarsversion i stället.", "För DLNA, välj Easy, Standard eller LAB i inställningarna.", "Ingen radio kontaktades."],
  no: ["Bytt til LAB-modus for å spille av DLNA-spor.", "Aktiver DLNA-biblioteket under {library}.", "Importer dette sporet på nytt fra DLNA-biblioteket.", "Denne radioen kunne ikke spille av formatet i DLNA-testene. Velg en 16-bitsversjon i stedet.", "Velg Easy, Standard eller LAB i innstillingene for å bruke DLNA.", "Ingen radio ble kontaktet."],
  fi: ["Siirry LAB-tilaan toistaaksesi DLNA-kappaleita.", "Ota DLNA-kirjasto käyttöön kohdassa {library}.", "Tuo tämä kappale uudelleen DLNA-kirjastosta.", "Tämä radio ei pystynyt toistamaan tätä tiedostomuotoa DLNA-testeissä. Valitse 16-bittinen versio.", "Valitse DLNA:ta varten asetuksista Easy, Standard tai LAB.", "Radioihin ei otettu yhteyttä."],
  pl: ["Przełącz na tryb LAB, aby odtwarzać utwory DLNA.", "Włącz bibliotekę DLNA w sekcji {library}.", "Zaimportuj ponownie ten utwór z biblioteki DLNA.", "Podczas testów DLNA to radio nie odtworzyło tego formatu. Wybierz wersję 16-bitową.", "Aby użyć DLNA, wybierz Easy, Standard lub LAB w ustawieniach.", "Nie nawiązano kontaktu z żadnym radiem."],
  cs: ["Pro přehrávání skladeb DLNA přepněte do režimu LAB.", "Zapněte knihovnu DLNA v části {library}.", "Importujte tuto skladbu z knihovny DLNA znovu.", "Při testech DLNA toto rádio nedokázalo přehrát daný formát. Zvolte 16bitovou verzi.", "Pro DLNA vyberte v nastavení Easy, Standard nebo LAB.", "Žádné rádio nebylo kontaktováno."],
  sk: ["Na prehrávanie skladieb DLNA prepnite do režimu LAB.", "Zapnite knižnicu DLNA v časti {library}.", "Znova importujte túto skladbu z knižnice DLNA.", "Pri testoch DLNA toto rádio nedokázalo prehrať daný formát. Vyberte 16-bitovú verziu.", "Pre DLNA vyberte v nastaveniach Easy, Standard alebo LAB.", "Žiadne rádio nebolo kontaktované."],
  hu: ["A DLNA-lejátszáshoz váltson LAB módra.", "Kapcsolja be a DLNA-könyvtárat a {library} menüben.", "Importálja újra ezt a számot a DLNA-könyvtárból.", "A DLNA-teszteken ez a rádió nem tudta lejátszani ezt a formátumot. Válasszon 16 bites változatot.", "A DLNA használatához válassza az Easy, Standard vagy LAB módot a beállításokban.", "Nem történt kapcsolatfelvétel a rádiókkal."],
  ro: ["Treci în modul LAB pentru redare DLNA.", "Activează biblioteca DLNA în {library}.", "Importă din nou această piesă din biblioteca DLNA.", "În testele DLNA, acest radio nu a putut reda acest format. Alege o versiune pe 16 biți.", "Pentru DLNA, alege Easy, Standard sau LAB în setări.", "Nu a fost contactat niciun radio."],
  bg: ["Превключете в режим LAB за възпроизвеждане чрез DLNA.", "Активирайте DLNA библиотеката в {library}.", "Импортирайте отново този запис от DLNA библиотеката.", "При тестовете с DLNA това радио не успя да възпроизведе този формат. Изберете 16-битова версия.", "За DLNA изберете Easy, Standard или LAB в настройките.", "Не е осъществена връзка с радио."],
  hr: ["Za reprodukciju putem DLNA prebacite se na način rada LAB.", "Uključite DLNA biblioteku u odjeljku {library}.", "Ponovno uvezite ovu pjesmu iz DLNA biblioteke.", "Ovaj radio tijekom DLNA testova nije mogao reproducirati taj format. Odaberite 16-bitnu verziju.", "Za DLNA u postavkama odaberite Easy, Standard ili LAB.", "Nije uspostavljena veza ni s jednim radiom."],
  sl: ["Za predvajanje prek DLNA preklopite v način LAB.", "Omogočite knjižnico DLNA v razdelku {library}.", "Znova uvozite to skladbo iz knjižnice DLNA.", "Ta radio med preizkusi DLNA ni mogel predvajati tega zapisa. Izberite 16-bitno različico.", "Za DLNA v nastavitvah izberite Easy, Standard ali LAB.", "Z nobenim radiem ni bil vzpostavljen stik."],
  el: ["Μεταβείτε στη λειτουργία LAB για αναπαραγωγή μέσω DLNA.", "Ενεργοποιήστε τη βιβλιοθήκη DLNA στην ενότητα {library}.", "Εισαγάγετε ξανά αυτό το κομμάτι από τη βιβλιοθήκη DLNA.", "Στις δοκιμές DLNA αυτό το ραδιόφωνο δεν μπόρεσε να αναπαραγάγει αυτή τη μορφή. Επιλέξτε έκδοση 16 bit.", "Για DLNA, επιλέξτε Easy, Standard ή LAB στις ρυθμίσεις.", "Δεν έγινε επικοινωνία με κανένα ραδιόφωνο."],
  tr: ["DLNA parçalarını çalmak için LAB moduna geçin.", "{library} altında DLNA kitaplığını etkinleştirin.", "Bu parçayı DLNA kitaplığından tekrar içe aktarın.", "Bu radyo DLNA testlerinde bu biçimi çalamadı. Bunun yerine 16 bitlik bir sürüm seçin.", "DLNA için ayarlarda Easy, Standard veya LAB seçin.", "Hiçbir radyoyla iletişim kurulmadı."],
  ru: ["Для воспроизведения через DLNA переключитесь в режим LAB.", "Включите медиатеку DLNA в разделе «{library}».", "Импортируйте этот трек из медиатеки DLNA ещё раз.", "Во время тестов DLNA этот радиоприёмник не смог воспроизвести данный формат. Выберите 16-битную версию.", "Для DLNA выберите в настройках Easy, Standard или LAB.", "Обращений к радиоприёмникам не было."],
  uk: ["Для відтворення через DLNA увімкніть режим LAB.", "Увімкніть бібліотеку DLNA в розділі «{library}».", "Імпортуйте цей трек із бібліотеки DLNA ще раз.", "Під час тестів DLNA цей радіоприймач не зміг відтворити цей формат. Виберіть 16-бітну версію.", "Для DLNA виберіть у налаштуваннях Easy, Standard або LAB.", "Звернень до радіоприймачів не було."],
  ja: ["DLNA の曲を再生するには LAB モードに切り替えてください。", "「{library}」で DLNA ライブラリを有効にしてください。", "この曲を DLNA ライブラリから再度取り込んでください。", "DLNA テストで、このラジオはこの形式を再生できませんでした。代わりに 16 ビット版を選んでください。", "DLNA を使うには、設定で Easy、Standard または LAB を選択してください。", "ラジオとの通信は行われていません。"],
  zh: ["请切换到 LAB 模式以播放 DLNA 曲目。", "请在“{library}”中启用 DLNA 媒体库。", "请从 DLNA 媒体库重新导入此曲目。", "在 DLNA 测试中，此收音机无法播放这种格式。请选择 16 位版本。", "如需使用 DLNA，请在设置中选择 Easy、Standard 或 LAB。", "未与任何收音机通信。"],
  "zh-Hant": ["請切換至 LAB 模式以播放 DLNA 曲目。", "請在「{library}」中啟用 DLNA 媒體庫。", "請從 DLNA 媒體庫重新匯入此曲目。", "在 DLNA 測試中，此收音機無法播放這種格式。請選擇 16 位元版本。", "若要使用 DLNA，請在設定中選擇 Easy、Standard 或 LAB。", "未與任何收音機通訊。"],
  ko: ["DLNA 곡을 재생하려면 LAB 모드로 전환하세요.", "{library}에서 DLNA 라이브러리를 활성화하세요.", "DLNA 라이브러리에서 이 곡을 다시 가져오세요.", "DLNA 테스트에서 이 라디오는 이 형식을 재생하지 못했습니다. 대신 16비트 버전을 선택하세요.", "DLNA를 사용하려면 설정에서 Easy, Standard 또는 LAB을 선택하세요.", "라디오와 통신하지 않았습니다."],
  th: ["เปลี่ยนเป็นโหมด LAB เพื่อเล่นเพลงผ่าน DLNA", "เปิดใช้คลัง DLNA ในเมนู{library}", "นำเข้าเพลงนี้จากคลัง DLNA อีกครั้ง", "ในการทดสอบ DLNA วิทยุเครื่องนี้เล่นไฟล์รูปแบบนี้ไม่ได้ โปรดเลือกเวอร์ชัน 16 บิตแทน", "หากต้องการใช้ DLNA ให้เลือก Easy, Standard หรือ LAB ในการตั้งค่า", "ไม่มีการติดต่อกับวิทยุเครื่องใด"],
};

export function dlnaStartMessage(code, language) {
  const index = reasons.indexOf(code);
  if (index < 0) return "";
  const key = globalThis.BasswiesnI18n?.normalizeLanguage?.(language) ?? language;
  const row = Object.hasOwn(rows, key) ? rows[key] : rows.en;
  const library = globalThis.BasswiesnI18n?.navigation?.(key)?.media || (key === "de" ? "Musikbibliothek" : "Music library");
  return row[index].replace("{library}", library) + " " + row.at(-1);
}
