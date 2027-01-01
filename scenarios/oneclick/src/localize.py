"""Bundle verified English strings without changing the Korean script for the printed edition."""
import json
import re
from pathlib import Path

BASE = Path(__file__).resolve().parent
# Match each source by its stable ID. These are summaries for the in-game reading list.
SOURCES = {
 '01': ('Sophos  ·  2022  /  p. 15',
        'Of 1,107 organizations that paid and recovered some data, 4% recovered everything. The figure was 2% each for lower and higher education. The remaining 96% in the survey recovered some data. Losing everything on the wheel is a fictional outcome, not a prediction.'),
 '02': ('Hiscox  ·  Cyber Readiness Report 2025',
        'Hiscox surveyed 5,750 people at small and medium-sized businesses in seven countries. Among businesses that paid a ransom, 31% said the attackers demanded more money.'),
 '03': ('CrowdStrike  ·  State of Ransomware Survey 2025',
        'In a survey of 1,100 security leaders, 83% of organizations that paid reported another attack and 93% reported data theft. Both can happen to the same organization. These figures alone do not establish that paying caused either outcome.'),
 '04': ('Korea Internet & Security Agency  ·  Ransomware Response Guide 2023',
        'Disconnect the affected device from the network and external storage. Preserve evidence and document the damage. Contact your security team. In South Korea, call 118 for help with hacking or privacy incidents.'),
 '05': ('UK NCSC  ·  Mitigating malware and ransomware attacks',
        'A synced folder may also receive the locked files. Keep an offline copy and test restoring it to a safe system. Paying may make you a target again. Attackers may also threaten to release stolen data.'),
 '06': ('US NIST  ·  Glossary entry for key logger',
        'A keylogger records the keys pressed on a computer. Masked passwords can still be exposed. A single warning sign cannot establish what caused an incident.'),
 '07': ('New Zealand Ministry of Justice  ·  Help for victims of cybercrime',
        'Stop sensitive tasks on the affected device. Use a trusted device to secure your email first, then change other accounts that share its password. Paying a ransom cannot guarantee recovery.'),
 '08': ('US FTC  ·  Recovering a hacked email or social media account',
        'Set a new, unique password and sign out on every device. Check multifactor authentication, recovery contacts, forwarding rules, sent mail and trash. Warn recipients.'),
 '09': ('Microsoft Research  ·  2023  /  p. 5',
        'Researchers studied 7,861 corporate accounts with leaked passwords, multifactor authentication and observed attack attempts in 2022. Multifactor authentication blocked about 98.6% of those attacks. The study did not measure prevention of keylogger infections.'),
 '10': ('Australian Cyber Security Centre  ·  Multi-factor authentication guide, p. 7',
        'Decline any sign-in request you did not initiate. Keep your verification codes private. If in doubt, find the official contact details yourself and confirm through that channel.'),
 '11': ('Cybereason  ·  Ransomware: The True Cost to Business 2021',
        'In a survey of 1,263 security professionals in seven countries, 80% of the organizations that paid a ransom reported another attack. The link opens the 2021 release. A separate infographic, “Ransomware: The True Cost to Business 2024”, reported that 78% of paying organizations were breached again, most within 12 months.')
}

STANDALONE_DEMO = {
 '지금부터 408호 서윤의 시점입니다. 바탕화면의 RansomwareDemo.exe를 열고 ‘가상 잠금 시작’을 누르세요.':
  'You are now in Seoyun’s room 408. Open RansomwareDemo.exe on the desktop and select Start fictional lock.',
 '검은 체험 창을 최소화하고 안내 창으로 돌아오세요. 실제 report.txt와 Windows 배경은 그대로입니다.':
  'Minimize the dark simulation window and return to the guide. The real report.txt and Windows wallpaper stay unchanged.',
 'RansomwareDemo.exe': 'RansomwareDemo.exe',
 '가상 잠금 시작 후 창 최소화하기': 'Start the fictional lock, then minimize the window',
 '체험 창에서 가상 report.txt를 선택하세요. 원문 대신 XOR 255 미리보기가 보이나요?':
  'Select fictional report.txt in the simulation window. Do you see an XOR 255 preview instead of the paper?',
 '‘복구하고 닫기’를 누르세요. 체험 창을 다시 열면 원본 상태에서 시작합니다. 실제 바탕화면 파일은 바뀌지 않습니다.':
  'Select Restore and close. Reopening the simulation starts with the original state. The real desktop file remains unchanged.',
 '가상 잠금 화면 확인하고 복구하기': 'Inspect the fictional lock and restore',
}

def translations(book):
    en = {}
    for path in ('en01.json','en22.json','en40.json','en-notices.json'):
        en.update(json.loads((BASE/path).read_text('utf-8-sig')))
    en.update(STANDALONE_DEMO)
    for source in book['sources']:
        en[source['title']], en[source['body']] = SOURCES[source['id']]
    required = [c['title'] for c in book['chapters']]
    for s in book['scenes']:
        required.extend(s.get(k,'') for k in ('time','title','cue','task','item'))
        for l in s['lines']:
            required.extend(l)
        for o in s['options']:
            required.extend([o['label'],o['feedback']])
        for name in ('items','notice'):
            required.extend(s.get(name,[]))
        for reason in s.get('explanations',[]):
            required.extend(reason.values())
        for o in s['options']:
            for warning in o.get('notices',[]):
                required.extend(warning.get('notice',[]))
        for pair in s.get('cards',[]):
            required.extend(pair)
    for key in set(required):
        if not key or not re.search('[가-힣]', key):
            continue
        placeholders = lambda val: sorted(re.findall('《[^》]*》',val))
        if re.fullmatch('《[^》]*》',key):
            en.setdefault(key,key)
        if not en.get(key) or placeholders(key) != placeholders(en[key]):
            raise ValueError(f'Check English text for {key!r}')
    return en
