"""The lines of the security reports in Indonesian and Chinese.

safety.py and checkup.py write English. A line is matched with its English pattern here and written again in the
other language, with the names and numbers copied as they are. A line without a translation stays English;
tests/test_report_language.py makes sure there is none.
"""
from __future__ import annotations

import re

# "{}" is a name or number. In a translation {0} is the first one, {1} the second.
LINES: list[tuple[str, str, str]] = [
    # in front of another line
    ("Link inside: {}", "Link di dalamnya: {0}", "里面的链接：{0}"),
    ("Attached file: {}", "File lampiran: {0}", "附件：{0}"),
    ("Sender's address: {}", "Alamat pengirim: {0}", "发件人地址：{0}"),
    ("Inside it, {}: {}", "Di dalamnya, {0}: {1}", "里面的 {0}：{1}"),
    # links
    ("This link runs code in your browser instead of opening a page.", "Link ini menjalankan kode di browser, bukan membuka halaman.", "这个链接会在浏览器里运行代码，而不是打开网页。"),
    ("This link is written in a broken way, which is sometimes done to get past filters.", "Link ini ditulis dengan cara yang rusak. Itu kadang sengaja dilakukan untuk lolos dari filter.", "这个链接的写法不正常，有时是为了躲过过滤。"),
    ("The part before the @ is a decoy. This link really goes to {}.", "Bagian sebelum @ cuma umpan. Link ini sebenarnya menuju {0}.", "@ 前面的部分是幌子，这个链接其实通向 {0}。"),
    ("It goes to a bare number address ({}). Real companies use a name.", "Link ini menuju alamat angka ({0}). Perusahaan asli memakai nama.", "它通向一个纯数字地址（{0}），正规公司会用域名。"),
    ("{} is written to look like {}, but it isn't {}'s site.", "{0} ditulis supaya mirip {1}, tapi itu bukan situs {2}.", "{0} 写得很像 {1}，但它不是 {2} 的网站。"),
    ("{} is one letter away from {}. Check the spelling.", "{0} cuma beda satu huruf dari {1}. Cek ejaannya.", "{0} 和 {1} 只差一个字母，请检查拼写。"),
    ("It uses the name {}, but the site really belongs to {}, which I don't know as {}'s.", "Link ini memakai nama {0}, tapi situsnya sebenarnya milik {1}, yang tidak aku kenal sebagai milik {2}.", "它用了 {0} 的名字，但网站其实属于 {1}，据我所知那不是 {2} 的。"),
    ("The address mixes letters from different alphabets to look like something else: {}.", "Alamatnya mencampur huruf dari abjad yang berbeda supaya mirip alamat lain: {0}.", "这个地址混用了不同文字的字母来冒充别的网站：{0}。"),
    ("The address has unusual letters: {}.", "Alamatnya memakai huruf yang tidak biasa: {0}.", "这个地址里有不寻常的字母：{0}。"),
    ("{} is a link shortener, so you can't see where it really goes.", "{0} adalah pemendek link, jadi tujuan aslinya tidak kelihatan.", "{0} 是短链接服务，看不出真正的去向。"),
    ("The ending {} is cheap and often used for scam sites.", "Akhiran {0} murah dan sering dipakai situs penipuan.", "{0} 这种后缀很便宜，诈骗网站常用。"),
    ("It asks you to log in or claim something on free hosting ({}), where anyone can put up a page.", "Link ini minta kamu login atau mengambil sesuatu di hosting gratis ({0}), tempat siapa pun bisa membuat halaman.", "它让你在免费托管网站（{0}）上登录或领取东西，那里谁都能建网页。"),
    ("It isn't encrypted (http, not https), so never type a password there.", "Link ini tidak terenkripsi (http, bukan https), jadi jangan pernah mengetik kata sandi di sana.", "它没有加密（是 http，不是 https），千万别在那里输入密码。"),
    ("It downloads a program ({}).", "Link ini mengunduh program ({0}).", "它会下载一个程序（{0}）。"),
    ("It has many parts in front so the real owner is hard to see: {}.", "Bagian depannya panjang sekali sehingga pemilik aslinya sulit dilihat: {0}.", "它前面加了很多段，让人看不清真正的主人：{0}。"),
    ("It passes you on to another site: {}.", "Link ini meneruskanmu ke situs lain: {0}.", "它会把你转到另一个网站：{0}。"),
    ("The text shows {}, but the link goes to {}.", "Tulisannya {0}, tapi link-nya menuju {1}.", "文字显示的是 {0}，但链接通向 {1}。"),
    # messages
    ("It asks for a password, code or card details. Real companies never ask for those in a message.", "Pesan ini meminta kata sandi, kode, atau data kartu. Perusahaan asli tidak pernah memintanya lewat pesan.", "它索要密码、验证码或银行卡信息。正规公司绝不会在消息里要这些。"),
    ("It pushes you to hurry or threatens to close something. Pressure is a classic trick.", "Pesan ini mendesakmu buru-buru atau mengancam menutup sesuatu. Tekanan adalah trik klasik.", "它催你赶快行动，或威胁要停用什么。制造压力是老套路。"),
    ("It promises money, a prize or free things.", "Pesan ini menjanjikan uang, hadiah, atau barang gratis.", "它承诺给你钱、奖品或免费的东西。"),
    ("It asks for money in a way you can't get back: gift cards, crypto or a quick transfer.", "Pesan ini meminta uang lewat cara yang tidak bisa ditarik kembali: kartu hadiah, kripto, atau transfer cepat.", "它要你用追不回来的方式付钱：礼品卡、加密货币或快速转账。"),
    ("Someone says they have a new number. Call the old one before you believe it.", "Seseorang bilang nomornya baru. Telepon nomor lamanya dulu sebelum percaya.", "有人说自己换了号码。先打原来的号码确认再相信。"),
    ("It wants you to install an app from a file. In Indonesia, wedding invitation and package .apk files steal bank codes.", "Pesan ini mau kamu memasang aplikasi dari file. Di Indonesia, file .apk undangan nikah dan resi paket mencuri kode bank.", "它要你用文件安装应用。在印尼，冒充婚礼请柬或快递单的 .apk 文件会偷银行验证码。"),
    ("It tells you to paste something into the Run box or a terminal. That trick makes you run the malware yourself.", "Kamu disuruh menempelkan sesuatu ke kotak Run atau terminal. Trik itu membuatmu menjalankan malware sendiri.", "它让你把内容粘贴到“运行”框或终端里。这是骗你亲手运行恶意软件的把戏。"),
    # scripts
    ("It downloads something and runs it straight away.", "Isinya mengunduh sesuatu lalu langsung menjalankannya.", "它会下载东西并立刻运行。"),
    ("It uses a Windows tool in a way that is known for loading malware (mshta, regsvr32, rundll32, certutil or bitsadmin).", "Isinya memakai alat Windows dengan cara yang dikenal untuk memuat malware (mshta, regsvr32, rundll32, certutil, atau bitsadmin).", "它使用 Windows 工具的方式常被用来加载恶意软件（mshta、regsvr32、rundll32、certutil 或 bitsadmin）。"),
    ("It turns off or bypasses your antivirus.", "Isinya mematikan atau melewati antivirusmu.", "它会关闭或绕过你的杀毒软件。"),
    ("It deletes backups or restore points, like ransomware does.", "Isinya menghapus cadangan atau titik pemulihan, seperti ransomware.", "它会删除备份或还原点，勒索软件就是这么做的。"),
    ("It can wipe files or a whole disk.", "Isinya bisa menghapus file atau seluruh disk.", "它可能清空文件甚至整个磁盘。"),
    ("It reads the passwords or cookies saved in your browser.", "Isinya membaca kata sandi atau cookie yang tersimpan di browsermu.", "它会读取浏览器里保存的密码或 Cookie。"),
    ("It sends data to a chat webhook or bot, a common way to steal things.", "Isinya mengirim data ke webhook atau bot chat, cara umum untuk mencuri data.", "它把数据发送到聊天 Webhook 或机器人，这是常见的偷数据方式。"),
    ("It makes itself start with Windows or on a schedule.", "Isinya membuat dirinya berjalan otomatis saat Windows menyala atau sesuai jadwal.", "它会让自己随 Windows 启动或定时运行。"),
    ("It records keys, the screen or the clipboard.", "Isinya merekam ketikan, layar, atau clipboard.", "它会记录键盘、屏幕或剪贴板。"),
    ("It hides its window or skips PowerShell's safety setting.", "Isinya menyembunyikan jendelanya atau melewati pengaman PowerShell.", "它会隐藏窗口，或跳过 PowerShell 的安全设置。"),
    ("It builds its real code from scrambled text, so you can't read what it does.", "Kode aslinya disusun dari teks acak, jadi tidak terbaca apa yang dilakukannya.", "它的真正代码藏在打乱的文字里，看不出它要做什么。"),
    ("It has a hidden command. Decoded, it says: {}", "Ada perintah tersembunyi. Setelah diterjemahkan, isinya: {0}", "里面有隐藏的命令，解码后是：{0}"),
    # logs
    ("{} failed logins from {}: someone is guessing passwords.", "{0} login gagal dari {1}: ada yang menebak kata sandi.", "来自 {1} 的 {0} 次登录失败：有人在猜密码。"),
    ("{} then logged in as {} after {} failures. Treat that account as broken into.", "{0} lalu berhasil login sebagai {1} setelah {2} kali gagal. Anggap akun itu sudah dibobol.", "{0} 在 {2} 次失败后以 {1} 登录成功。请当作该账号已被攻破。"),
    ("{} web requests look like attack attempts, and {} of them got a normal answer. Look at those first.", "{0} permintaan web terlihat seperti percobaan serangan, dan {1} di antaranya mendapat jawaban normal. Periksa yang itu dulu.", "{0} 个网页请求像是攻击尝试，其中 {1} 个得到了正常响应。先看那些。"),
    ("{} web requests look like attack attempts. None got a normal (2xx) answer.", "{0} permintaan web terlihat seperti percobaan serangan. Tidak ada yang mendapat jawaban normal (2xx).", "{0} 个网页请求像是攻击尝试，没有一个得到正常响应（2xx）。"),
    ("{} failed Windows logins (event 4625).", "{0} login Windows gagal (event 4625).", "{0} 次 Windows 登录失败（事件 4625）。"),
    ("The log says a new user account was created (event 4720).", "Menurut log, akun pengguna baru dibuat (event 4720).", "日志显示：新建了一个用户账号（事件 4720）。"),
    ("The log says someone was added to a powerful group such as Administrators (event 4732).", "Menurut log, seseorang ditambahkan ke grup berkuasa seperti Administrators (event 4732).", "日志显示：有人被加入 Administrators 之类的高权限组（事件 4732）。"),
    ("The log says a new service was installed (event {}).", "Menurut log, layanan baru dipasang (event {0}).", "日志显示：安装了一个新服务（事件 {0}）。"),
    ("The log says the security log was cleared (event 1102), which attackers do to hide.", "Menurut log, log keamanan dihapus (event 1102). Penyerang melakukannya untuk bersembunyi.", "日志显示：安全日志被清空（事件 1102），攻击者会这样隐藏自己。"),
    ("The log says a log was cleared (event 104).", "Menurut log, sebuah log dihapus (event 104).", "日志显示：有一份日志被清空（事件 104）。"),
    ("The log says Defender found malware (event 1116).", "Menurut log, Defender menemukan malware (event 1116).", "日志显示：Defender 发现了恶意软件（事件 1116）。"),
    ("The log says Defender acted on malware (event 1117).", "Menurut log, Defender menindak malware (event 1117).", "日志显示：Defender 处理了恶意软件（事件 1117）。"),
    # emails
    ("It comes from {}, but your answer would go to {}.", "Email ini datang dari {0}, tapi balasanmu akan terkirim ke {1}.", "它来自 {0}，但你的回复会发到 {1}。"),
    ('The sender calls itself "{}" but writes from {}.', 'Pengirimnya menyebut diri "{0}" tapi menulis dari {1}.', "发件人自称“{0}”，却是从 {1} 发来的。"),
    ("The mail server says the sender is not who it claims to be (DMARC failed).", "Server email bilang pengirimnya bukan yang ia akui (DMARC gagal).", "邮件服务器表示发件人身份不实（DMARC 未通过）。"),
    ("The sender could not be verified (SPF or DKIM failed).", "Pengirimnya tidak bisa dipastikan (SPF atau DKIM gagal).", "无法核实发件人（SPF 或 DKIM 未通过）。"),
    ("It has {} links. I checked the first {}.", "Ada {0} link. Aku mengecek {1} yang pertama.", "里面有 {0} 个链接，我检查了前 {1} 个。"),
    # files
    ("The file name has a hidden character that turns letters around, to hide what kind of file it is.", "Nama filenya punya karakter tersembunyi yang membalik huruf, untuk menyembunyikan jenis filenya.", "文件名里有一个会颠倒字母的隐藏字符，用来掩盖文件类型。"),
    ("It pretends to be a {} file, but it's really a {}, which runs when you open it.", "File ini pura-pura {0}, padahal sebenarnya {1}, yang langsung berjalan kalau dibuka.", "它假装是 {0} 文件，其实是 {1}，一打开就会运行。"),
    ("It's an Android app from outside the Play Store. Apps like this, sent as invitations or package receipts, steal bank codes.", "Ini aplikasi Android dari luar Play Store. Aplikasi seperti ini, yang dikirim sebagai undangan atau resi paket, mencuri kode bank.", "这是 Play 商店以外的安卓应用。这类冒充请柬或快递单的应用会偷银行验证码。"),
    ("A {} file runs or opens other things when you click it, and people rarely send one for a good reason.", "File {0} menjalankan atau membuka hal lain saat diklik, dan jarang ada alasan baik untuk mengirimnya.", "点击 {0} 文件会运行或打开别的东西，很少有人出于正当理由发送它。"),
    ("It's a {}: opening it runs or changes things on your PC.", "Ini file {0}: membukanya akan menjalankan atau mengubah sesuatu di PC-mu.", "这是 {0} 文件：打开它会在你的电脑上运行或更改东西。"),
    ("This PDF tries to start a program.", "PDF ini mencoba menjalankan program.", "这个 PDF 试图启动程序。"),
    ("This PDF contains a script, which normal documents rarely need.", "PDF ini berisi skrip, yang jarang dibutuhkan dokumen biasa.", "这个 PDF 含有脚本，普通文档很少需要。"),
    ("Another file is hidden inside this PDF.", "Ada file lain tersembunyi di dalam PDF ini.", "这个 PDF 里藏着另一个文件。"),
    ("The PDF is encrypted, so I can only see part of it.", "PDF ini terenkripsi, jadi aku cuma bisa melihat sebagian.", "这个 PDF 已加密，我只能看到一部分。"),
    ('It contains macros, small programs inside the document. Never press "Enable content" unless you expected them.', 'Dokumen ini berisi makro, program kecil di dalam dokumen. Jangan tekan "Enable content" kecuali kamu memang menunggunya.', "它含有宏，也就是文档里的小程序。除非你本来就知道，否则别点“启用内容”。"),
    ("It uses old Excel 4 macros, which today are almost only used by malware.", "File ini memakai makro Excel 4 lama, yang sekarang hampir hanya dipakai malware.", "它使用旧的 Excel 4 宏，如今几乎只有恶意软件才用。"),
    ("Another object or file is packed inside this document.", "Ada objek atau file lain di dalam dokumen ini.", "这个文档里还装着别的对象或文件。"),
    ("Part of the document was too big to check.", "Sebagian dokumen terlalu besar untuk dicek.", "文档有一部分太大，无法检查。"),
    ("It loads something from outside as soon as you open it: {}", "Begitu dibuka, file ini memuat sesuatu dari luar: {0}", "一打开它就会从外部加载内容：{0}"),
    ("It has a field that can start another program (DDE).", "Ada bagian yang bisa menjalankan program lain (DDE).", "里面有能启动其他程序的字段（DDE）。"),
    ("It's a damaged or unusual zip, so I couldn't look inside.", "Zip ini rusak atau tidak biasa, jadi aku tidak bisa melihat isinya.", "这个 zip 已损坏或格式特殊，我看不到里面。"),
    ("Part of the document couldn't be read.", "Sebagian dokumen tidak bisa dibaca.", "文档有一部分读不出来。"),
    ("The archive has a password. Scammers do that so antivirus can't look inside, and neither can I.", "Arsip ini memakai kata sandi. Penipu melakukannya supaya antivirus tidak bisa melihat isinya, dan aku juga tidak bisa.", "这个压缩包有密码。骗子这样做是为了不让杀毒软件查看，我也看不了。"),
    ("It unpacks to an enormous size, which can freeze a PC (a zip bomb).", "Ukurannya jadi luar biasa besar saat dibuka dan bisa membuat PC macet (zip bomb).", "它解压后会变得极大，可能让电脑卡死（压缩炸弹）。"),
    ("It holds {} programs or scripts in total.", "Totalnya ada {0} program atau skrip di dalamnya.", "里面一共有 {0} 个程序或脚本。"),
    ("Your antivirus recognises this as malware.", "Antivirusmu mengenalinya sebagai malware.", "你的杀毒软件认出这是恶意软件。"),
    ("It's a Windows program with the wrong file name, so it's hiding what it is.", "Ini program Windows dengan nama file yang salah, jadi ia menyembunyikan jati dirinya.", "这是一个文件名不对的 Windows 程序，它在隐藏自己的身份。"),
    ("It's a shortcut that can start any command.", "Ini pintasan yang bisa menjalankan perintah apa pun.", "这是一个能启动任何命令的快捷方式。"),
    ("I can't look inside this kind of archive.", "Aku tidak bisa melihat isi arsip jenis ini.", "我看不了这种压缩包的内容。"),
    ("It's a web page file with a password box. Sent as a file, that is almost always a fake login page.", "Ini file halaman web dengan kolom kata sandi. Kalau dikirim sebagai file, hampir selalu itu halaman login palsu.", "这是带密码框的网页文件。以文件形式发来的，几乎都是假登录页。"),
    ("Your antivirus doesn't recognise it as malware.", "Antivirusmu tidak mengenalinya sebagai malware.", "你的杀毒软件没有认出它是恶意软件。"),
    ("I got no answer from your antivirus about this one.", "Aku tidak mendapat jawaban dari antivirusmu soal yang ini.", "关于这个，你的杀毒软件没有给出答复。"),
    ("SHA-256, if you want to look it up on virustotal.com yourself: {}", "SHA-256, kalau kamu mau mencarinya sendiri di virustotal.com: {0}", "SHA-256，你可以自己在 virustotal.com 上查：{0}"),
    ("and {} smaller things.", "dan {0} hal kecil lainnya.", "还有 {0} 个小问题。"),
    # the PC: antivirus and firewall
    ("Microsoft Defender is on and watching.", "Microsoft Defender menyala dan berjaga.", "Microsoft Defender 已开启，正在保护。"),
    ("Defender's virus list is {} old.", "Daftar virus Defender sudah berumur {0}.", "Defender 的病毒库已有 {0}没更新。"),
    ("Defender has no virus list yet.", "Defender belum punya daftar virus.", "Defender 还没有病毒库。"),
    ("The last virus scan was {} ago.", "Pemindaian virus terakhir {0} yang lalu.", "上次病毒扫描是 {0}前。"),
    ("I see no finished virus scan.", "Aku tidak melihat ada pemindaian virus yang selesai.", "没有看到已完成的病毒扫描。"),
    ("Defender's Tamper Protection is off, so malware could switch Defender off.", "Tamper Protection di Defender mati, jadi malware bisa mematikan Defender.", "Defender 的篡改防护已关闭，恶意软件可能会关掉 Defender。"),
    ("{} is your active antivirus.", "Antivirus aktifmu adalah {0}.", "你正在使用的杀毒软件是 {0}。"),
    ("Your antivirus isn't watching: Defender's real-time protection is off. Turn it on in Windows Security.", "Antivirusmu tidak berjaga: perlindungan real-time Defender mati. Nyalakan di Windows Security.", "你的杀毒软件没有在保护：Defender 的实时保护已关闭。请在“Windows 安全中心”里打开。"),
    ("The Windows firewall is off for: {} networks.", "Firewall Windows mati untuk jaringan: {0}.", "Windows 防火墙在这些网络上是关闭的：{0}。"),
    ("The Windows firewall is on for every network.", "Firewall Windows menyala untuk semua jaringan.", "Windows 防火墙在所有网络上都已开启。"),
    # ports
    ("Other devices on your network can reach {} ({}). If only this PC uses it, turn off the firewall rule {} in Windows Defender Firewall, Advanced settings, Inbound Rules.", "Perangkat lain di jaringanmu bisa mengakses {0} ({1}). Kalau hanya PC ini yang memakainya, matikan aturan firewall {2} di Windows Defender Firewall, Advanced settings, Inbound Rules.", "你网络里的其他设备可以访问 {0}（{1}）。如果只有这台电脑用它，请关闭防火墙规则 {2}（Windows Defender 防火墙 → 高级设置 → 入站规则）。"),
    ("Other devices on your network can reach {} ({}). If only this PC uses it, turn off the firewall rules {} in Windows Defender Firewall, Advanced settings, Inbound Rules.", "Perangkat lain di jaringanmu bisa mengakses {0} ({1}). Kalau hanya PC ini yang memakainya, matikan aturan firewall {2} di Windows Defender Firewall, Advanced settings, Inbound Rules.", "你网络里的其他设备可以访问 {0}（{1}）。如果只有这台电脑用它，请关闭防火墙规则 {2}（Windows Defender 防火墙 → 高级设置 → 入站规则）。"),
    ("Other devices on your network can reach {} ({}). If only this PC uses it, turn it off in Windows.", "Perangkat lain di jaringanmu bisa mengakses {0} ({1}). Kalau hanya PC ini yang memakainya, matikan di Windows.", "你网络里的其他设备可以访问 {0}（{1}）。如果只有这台电脑用它，请在 Windows 里关掉。"),
    ("{} listens to your network ({}). I couldn't tell if the firewall blocks it.", "{0} terbuka ke jaringanmu ({1}). Aku tidak bisa memastikan apakah firewall memblokirnya.", "{0} 正在监听你的网络（{1}）。我无法确定防火墙有没有拦住它。"),
    ("Other devices on your network can also reach: {}.", "Perangkat lain di jaringanmu juga bisa mengakses: {0}.", "你网络里的其他设备还可以访问：{0}。"),
    ("Listening, but I found no firewall rule that lets others in: {}.", "Terbuka, tapi aku tidak menemukan aturan firewall yang mengizinkan perangkat lain masuk: {0}.", "正在监听，但没有找到允许别人访问的防火墙规则：{0}。"),
    ("Also listening to your network: {}.", "Juga terbuka ke jaringanmu: {0}.", "也在监听你的网络：{0}。"),
    ("Only Windows itself listens to your network.", "Hanya Windows sendiri yang terbuka ke jaringanmu.", "只有 Windows 本身在监听你的网络。"),
    # Windows
    ("This is Windows 10 or older. Microsoft ended its normal security updates in October 2025.", "Ini Windows 10 atau lebih lama. Microsoft menghentikan pembaruan keamanan biasanya pada Oktober 2025.", "这是 Windows 10 或更旧的版本。微软已在 2025 年 10 月停止常规安全更新。"),
    ("Windows needs a restart to finish installing updates.", "Windows perlu dimulai ulang untuk menyelesaikan pembaruan.", "Windows 需要重启才能装完更新。"),
    ("User Account Control is off, so any program gets full rights without asking.", "User Account Control mati, jadi program apa pun mendapat hak penuh tanpa bertanya.", "用户账户控制已关闭，任何程序都能不经询问获得全部权限。"),
    ('Windows gives programs admin rights without asking. Search Windows for "User Account Control" and move the slider up.', 'Windows memberi program hak admin tanpa bertanya. Cari "User Account Control" di Windows dan geser penggesernya ke atas.', "Windows 会不经询问就给程序管理员权限。在 Windows 里搜索 “User Account Control”（用户账户控制），把滑块往上调。"),
    ("Remote Desktop is on. Turn it off if you don't use it.", "Remote Desktop menyala. Matikan kalau tidak kamu pakai.", "远程桌面已开启。不用的话请关掉。"),
    ("The old file sharing protocol SMB1 is on. WannaCry spread through it.", "Protokol berbagi file lama SMB1 menyala. WannaCry menyebar lewat situ.", "旧的文件共享协议 SMB1 已开启，WannaCry 就是通过它传播的。"),
    ("Secure Boot is off.", "Secure Boot mati.", "安全启动已关闭。"),
    ("The Windows drive is encrypted.", "Drive Windows terenkripsi.", "Windows 所在的磁盘已加密。"),
    ("The Windows drive isn't encrypted. That matters if the PC could be stolen.", "Drive Windows tidak terenkripsi. Itu penting kalau PC-nya bisa dicuri.", "Windows 所在的磁盘没有加密。如果电脑可能被偷，这就很重要。"),
    ("The last Windows update was installed {} ago ({}).", "Pembaruan Windows terakhir dipasang {0} yang lalu ({1}).", "上次安装 Windows 更新是 {0}前（{1}）。"),
    ("{} update is waiting: {}.", "{0} pembaruan menunggu: {1}.", "有 {0} 个更新待安装：{1}。"),
    ("{} updates are waiting: {}.", "{0} pembaruan menunggu: {1}.", "有 {0} 个更新待安装：{1}。"),
    ("Windows knows of no waiting updates.", "Windows tidak melihat ada pembaruan yang menunggu.", "Windows 没有发现待安装的更新。"),
    ("No hurry: {} driver update waiting ({}).", "Tidak mendesak: {0} pembaruan driver menunggu ({1}).", "不着急：有 {0} 个驱动更新待安装（{1}）。"),
    ("No hurry: {} driver updates waiting ({}).", "Tidak mendesak: {0} pembaruan driver menunggu ({1}).", "不着急：有 {0} 个驱动更新待安装（{1}）。"),
    # startup and hosts
    ("{} runs a hidden or downloaded command: {}", "{0} menjalankan perintah tersembunyi atau hasil unduhan: {1}", "{0} 会运行隐藏的或下载来的命令：{1}"),
    ("{} was changed after its maker signed it: {}", "{0} diubah setelah ditandatangani pembuatnya: {1}", "{0} 在厂商签名之后被改动过：{1}"),
    ("{} has no valid signature and runs from an odd folder: {}", "{0} tidak punya tanda tangan sah dan berjalan dari folder yang aneh: {1}", "{0} 没有有效签名，而且从奇怪的文件夹运行：{1}"),
    ("{} runs a script: {}", "{0} menjalankan skrip: {1}", "{0} 会运行脚本：{1}"),
    ("{} isn't signed by a known maker. Do you recognise it? {}", "{0} tidak ditandatangani pembuat yang dikenal. Apa kamu mengenalnya? {1}", "{0} 没有已知厂商的签名。你认识它吗？{1}"),
    ("{} programs start with Windows: {}.", "{0} program berjalan saat Windows menyala: {1}.", "有 {0} 个程序随 Windows 启动：{1}。"),
    ("{} programs start with Windows.", "{0} program berjalan saat Windows menyala.", "有 {0} 个程序随 Windows 启动。"),
    ("The hosts file sends {} to {}. Some programs and blocklists do that on purpose. If you don't know where it comes from, it's a warning sign.", "File hosts mengarahkan {0} ke {1}. Beberapa program dan daftar blokir sengaja melakukannya. Kalau kamu tidak tahu asalnya, itu tanda bahaya.", "hosts 文件把 {0} 指向 {1}。有些程序和屏蔽列表会故意这样做。如果你不知道它从哪来，就要警惕。"),
]

# What can stand in place of a "{}".
PHRASES: list[tuple[str, str, str]] = [
    ('The startup program "{}"', 'Program startup "{0}"', "启动程序“{0}”"),
    ('The scheduled task "{}"', 'Tugas terjadwal "{0}"', "计划任务“{0}”"),
    ("{} site names, such as {},", "{0} nama situs, misalnya {1},", "{0} 个网站名（例如 {1}）"),
    ("ports {}", "port {0}", "端口 {0}"), ("port {}", "port {0}", "端口 {0}"),
    ("{} days", "{0} hari", "{0} 天"), ("{} day", "{0} hari", "{0} 天"),
    ("FTP file sharing", "berbagi file FTP", "FTP 文件共享"), ("SSH remote login", "login jarak jauh SSH", "SSH 远程登录"),
    ("VNC remote control", "kendali jarak jauh VNC", "VNC 远程控制"),
    ("Windows remote management", "pengelolaan Windows jarak jauh", "Windows 远程管理"),
    ("Ollama, Loji's model", "Ollama, model Loji", "Ollama（Loji 的模型）"), ("Loji's core", "inti Loji", "Loji 的核心"),
    ("Hermes, Loji's tools", "Hermes, alat Loji", "Hermes（Loji 的工具）"),
    ("a MySQL database", "database MySQL", "MySQL 数据库"), ("a Postgres database", "database Postgres", "Postgres 数据库"),
    ("a Redis database", "database Redis", "Redis 数据库"), ("a MongoDB database", "database MongoDB", "MongoDB 数据库"),
    # "couldn't check"
    ("antivirus", "antivirus", "杀毒软件"), ("firewall", "firewall", "防火墙"), ("open ports", "port terbuka", "开放端口"),
    ("drive encryption", "enkripsi drive", "磁盘加密"), ("Secure Boot", "Secure Boot", "安全启动"),
    ("Windows settings", "pengaturan Windows", "Windows 设置"), ("last Windows update", "pembaruan Windows terakhir", "上次 Windows 更新"),
    ("waiting updates", "pembaruan yang menunggu", "待安装的更新"), ("startup programs", "program startup", "启动程序"),
    ("hosts file", "file hosts", "hosts 文件"),
]
_COLUMN = {"Indonesian": 1, "Chinese": 2}
_AND = {"Indonesian": " dan ", "Chinese": " 和 "}
_MORE = {"Indonesian": " dan lainnya", "Chinese": " 等"}


def _compile(rows):
    return [(re.compile(re.escape(row[0]).replace(r"\{\}", "(.+?)"), re.IGNORECASE | re.DOTALL), row) for row in rows]


_LINES, _PHRASES = _compile(LINES), _compile(PHRASES)
_PREFIXES = {row[0] for row in LINES[:4]}


def _value(text: str, language: str) -> str:
    for pattern, row in _PHRASES:
        m = pattern.fullmatch(text)
        if m:
            return row[_COLUMN[language]].format(*(_value(v, language) for v in m.groups()))
    text = re.sub(r";? and more(?=$|\))", lambda m: _MORE[language], text)
    return re.sub(r'(?<=["\d]) and (?=["\d])', lambda m: _AND[language], text)


def translate(text: str, language: str) -> str:
    """One report line, or one "couldn't check" item. English and unknown lines come back unchanged."""
    if language not in _COLUMN:
        return text
    for pattern, row in _LINES:
        m = pattern.fullmatch(text)
        if m:
            values = list(m.groups())
            inner = translate(values.pop(), language) if row[0] in _PREFIXES else None
            values = [_value(v, language) for v in values] + ([inner] if inner is not None else [])
            return row[_COLUMN[language]].format(*values)
    return _value(text, language)
