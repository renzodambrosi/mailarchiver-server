"""Small bounded boolean grammar. Only parameterized leaf predicates enter SQL."""
import re

TOKEN = re.compile(r'"[^"]*"|[()&|]|[^()&|"]+')


def expression(text, leaf):
    if len(text)>4096:
        raise ValueError("Espressione troppo lunga")
    if not any(t in text for t in "&|()"):
        return leaf(text)
    parts=TOKEN.findall(text)
    if "".join(parts)!=text:
        raise ValueError("Virgolette non chiuse")
    tokens=[]
    buf=[]
    for part in parts:
        if part in ("(",")","&","|"):
            value="".join(buf).strip()
            if value:
                tokens.append(value)
            tokens.append(part)
            buf=[]
        else:
            buf.append(part)
    if "".join(buf).strip():
        tokens.append("".join(buf).strip())
    if len(tokens)>96:
        raise ValueError("Troppi termini")
    tokens.append(None)
    pos=0

    def atom():
        nonlocal pos
        token=tokens[pos]
        if token in (None,")","&","|"):
            raise ValueError("Termine mancante")
        pos+=1
        if token!="(":
            return leaf(token)
        sql=disjunction()
        if tokens[pos]!=")":
            raise ValueError("Manca una parentesi chiusa")
        pos+=1
        return sql

    def conjunction():
        nonlocal pos
        terms=[atom()]
        while tokens[pos]=="&":
            pos+=1
            terms.append(atom())
        return "("+" AND ".join(terms)+")"

    def disjunction():
        nonlocal pos
        terms=[conjunction()]
        while tokens[pos]=="|":
            pos+=1
            terms.append(conjunction())
        return "("+" OR ".join(terms)+")"

    sql=disjunction()
    if tokens[pos] is not None:
        raise ValueError("Operatore mancante o parentesi non bilanciate")
    return sql
