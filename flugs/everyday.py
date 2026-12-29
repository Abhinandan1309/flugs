"""Everyday English, which the speech model already hears well.

A program called Clock or Click to Do must not turn “click” into “clock”. So names made only of these words get no
help, and these words are never taken for a misheard name.
"""
import re

WORDS = frozenset("""
a able about above access account across action add address after again against all almost alone along already also always
am an and another answer any anything app application apps are area around as ask at attach away back backup bar be because
been before begin behind below best better between big bigger bin black block blue board body bold book both bottom box
break bright bring brown browser build button buy by calculator calendar call camera can cancel card care carry cell center
centre change character chart chat check choose class clean clear click clip clock close code cold color colour column
command comment common company complete component computer configuration confirm connect connection contact continue control
copy corner correct could count cover create current cut dark data date day delete desktop detail dialog did different digital
directory disk display do document does done don't door double down download draft drag draw drive drop each early easy edit
eight email empty end enter error even event every everyone everything example exit explorer extra face fact far fast feedback
few field file fill film films filter final find fine finish first fit five fix folder follow font for form format forward
found four free friday from front full game games get give go going gone good got great green group had half hand happen has
have he health hear hello help her here hide high him his hit hold home hour house how i i'm if image important in inbox
information insert inside into is it it's item its join just keep key keyboard kind know language large last late later latest
layout learn leave left less let letter level light like line link list little live local lock log long look low made mail main
make man management manager many map maps mark may me mean media meet meeting member memory menu message middle might minute
mixed monday money monitor month more morning most mouse move movie much music mute my name near need new news next nice night
nine no none normal not note notepad notes nothing now number of off office often oh ok okay old on once one online only open
option options or orange order other our out outside over own page paint pan panel paper part password paste pause pay people
performance person phone photo photos pick picture pin place play player please point policy post power present press print
problem process program project public pull push put question quick quickly quiet quit quite rather read reader ready really
receive recent record recorder red refresh release remote remove rename repeat replace reply report request resource restart
result return review right room row rule run same saturday save say scan schedule scheduler screen scroll search second section
security see select send sent sentence service services set settings seven shape share sheet short shot should show shut side
sign simple since single six size skip slide slides slow small so some something soon sorry sound space speak speaker speed
spell spreadsheet start state status step steps still stop store story street subject submit such summary sun sunday sure
switch system tab table take talk task team tell ten terminal test text than thank thanks that the their them then there these
they thing things think third this those three through thursday time title to today together told tomorrow tonight too tool
tools top total track trash tree try tuesday turn two type under underline undo unlock until up update upload us use user very
video view viewer voice volume wait wake want was watch way we weather web website wednesday week well went were what when
where which while white who why wide will window windows with without word words work world would write wrong year yellow yes
yesterday yet you your zero zoom
""".split())


def everyday(text: str) -> bool:
    """Whether these are only ordinary words, or numbers."""
    words = re.findall(r"[a-z0-9']+", text.lower().replace("’", "'"))
    return all(w in WORDS or w.isdigit() or len(w) < 2 for w in words)


def spoken(program: str) -> list[str]:
    """The ways people name a program, without the maker or what is in brackets: “Edge” for Microsoft Edge."""
    short = re.sub(r"\s*\(.*?\)|[®™]", "", program).strip()
    bare = re.sub(r"^(?:Microsoft|Google|Windows|Mozilla|Adobe|Dell|Intel) (?=\S{3})", "", short)
    return [n for n in dict.fromkeys((short, bare)) if len(n) >= 3 and not everyday(n)]
