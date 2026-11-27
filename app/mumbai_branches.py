"""Bank-specific choices and office-managed branch additions."""
import json
import re
from pathlib import Path

SEED = json.loads(Path(__file__).with_name('mumbai_branch_seed.json').read_text(encoding='utf-8'))
SETTING = 'mumbai_added_bank_branches'
ALIASES = {
    'IDFC First Bank Limited': ('IDFC First Bank Ltd', 'IDFC First Bank', 'IDFC'),
    'DCB': ('DCB Bank Limited', 'DCB Bank'),
    'PNB Housing': ('PNB Housing Finance', 'PNB Housing Finance Ltd', 'PNB Housing Finance Limited'),
    'Niwas Housing Finance Ltd': ('Niwas Housing Finance', 'Niwas'),
    'Standard Chartered Bank': ('SCB', 'Standard Charted Bank'),
    'Singularity': ('Singularity Credit World Private Limited',),
    'HDB Financial Services Limited': ('HDB Financial Services', 'HDB'),
    'EQUITAS': ('Equitas Small Finance Bank', 'Equitas Small Finance Bank Ltd'),
}


def key(value):
    return re.sub(r'[^a-z0-9]', '', str(value or '').casefold())


def canonical(value):
    normalized = key(value)
    for bank in SEED:
        if normalized in {key(bank), *(key(name) for name in ALIASES.get(bank, ()))}:
            return key(bank)
    return normalized


def catalog(store, configured, existing_banks, choices):
    records = {}
    names = set(existing_banks) | set(choices)
    known = set()
    for bank in configured:
        bank_keys = [canonical(name) for name in [bank['name'], *bank.get('aliases', [])]]
        root = next((k for k in bank_keys if any(k == key(name) for name in SEED)), bank_keys[0])
        for name in [bank['name'], *bank.get('aliases', [])]:
            records[key(name)] = root
            known.add(canonical(name))
    for name in SEED:
        if canonical(name) not in known:
            names.add(name)
    for name in names:
        records.setdefault(key(name), canonical(name))
    merged = {key(bank): list(options) for bank, options in SEED.items()}
    for bank, additions in store.setting(SETTING, {}).items():
        merged.setdefault(bank, []).extend(additions)
    bank_choices = {
        name: sorted({v.casefold(): v for v in merged.get(root, [])}.values(), key=str.casefold)
        for name, root in records.items()
    }
    return {'banks': sorted(names, key=str.casefold), 'bank_branches': bank_choices}, records


def add(store, body, user, configured, existing_banks, choices):
    if user['role'] not in {'admin', 'staff'}:
        raise PermissionError('Only a back office or administrator can add a branch')
    bank = body.get('bank')
    branch = body.get('branch')
    if not isinstance(bank,str) or not isinstance(branch,str) or any(ord(c)<32 for c in branch):
        raise ValueError('Select a bank and enter a branch name')
    branch = ' '.join(branch.split())
    if not 1 <= len(branch) <= 150:
        raise ValueError('Enter a branch name of up to 150 characters')
    with store.lock:
        data, roots = catalog(store,configured,existing_banks,choices)
        selected = key(bank)
        if not selected or selected not in {key(n) for n in data['banks']}:
            raise ValueError('Select a bank from the Bank list first')
        existing = next((v for v in data['bank_branches'][selected] if v.casefold()==branch.casefold()), None)
        if existing:
            return {'name':existing,'branches':data['bank_branches'][selected]}
        root = roots[selected]
        additions = store.setting(SETTING,{})
        additions.setdefault(root,[]).append(branch)
        with store.db() as con:
            con.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',(SETTING,json.dumps(additions)))
            store.audit(con,user['name'],'bank_branch_added','',{'bank':bank,'branch':branch})
        return {'name':branch,'branches':sorted([*data['bank_branches'][selected],branch],key=str.casefold)}
