"""Stable choice IDs, cumulative prefixes. Neutral responses retain their meaning but never train."""
from discovery.choice_model import ChoiceModel

VERSION = 1
LEVELS = (0, 10, 25, 50)  # Frozen levels for the separate review experiment.
QUESTIONNAIRE_SIZES = (15, 30, 50)
OPTIONS = ("left", "right", "both", "neither", "unsure", "unfamiliar", "skip")
# Option labels describe choices, not new claims about any individual title.
BANK = """
Which movie would you pick?|perception Someone can’t tell dreams from real memories|theft A crew plans an elaborate heist
Which shelf would you browse first?|story Movies that share a theme|creator Movies by the same filmmaker
A friend recommends two movies. Which do you try?|gems One hardly anyone’s heard of|popular One that’s a big hit with audiences
What are you in the mood for tonight?|mystery A mystery I can try to solve|comedy A comedy
Where would you like the story to take you?|frontier Into outer space|fantasy To a world where magic is real
Which opening scene grabs you?|underworld A crime family splits over who to trust|control Cameras follow people wherever they go
Same story, two versions. Which would you watch?|animation Animation|live Live action
You’ve got time for two movies. What’s the plan?|horror Two horror movies|romance Two love stories
Which era do you prefer for movies?|classic Before 1990|modern 2010 or later
After the credits roll, what should Curata suggest?|seed Movies like the one I just watched|story Movies with a theme that’s new to me
What keeps you on edge?|obsession An obsession taking over someone’s life|action Someone racing against the clock
Which mystery would you watch?|investigation A detective follows a trail of clues|time A crime gets reported before it happens
What kind of adventure sounds good?|journey A quest from an old legend|western A western
Which story would keep you watching?|collapse A society starts to fall apart|vendetta Someone sets out to get even
What would you make time for this week?|documentary A documentary|drama A scripted drama
What language would you like to hear in a movie?|world A language other than English|english English
What’s your kind of sci-fi?|contact Humans meet aliens for the first time|control A government controls every part of daily life
In a heist movie, who would you rather follow?|theft The crew planning the robbery|investigation The detectives on their trail
Which story sounds better?|growing Growing up|romance Falling in love
When a movie pokes fun at society, what do you enjoy most?|society What it says about how we live|comedy The jokes
Which list would help you pick your next movie?|acclaimed Top-rated movies|gems Great movies most people missed
Which story from the past interests you?|history A historical drama|war A look at daily life during a war
You’ve got a free Saturday. What’s on?|family A movie the whole family can watch|thriller A tense thriller
What would you look for on movie night?|music Movies about musicians and performers|adventure Adventure movies
Which movies would you watch again?|nineties Movies from 1990 through 2009|classic Movies made before 1990
Which show would you keep watching?|crime A show about solving a crime|science A sci-fi or fantasy show
Whose story are you more curious about?|obsession Someone caught up in an obsession|growing Someone figuring out where they belong
Which sounds like a fun change of pace?|world A movie in a language I rarely hear|time A movie that tells the story out of order
Which would you rather see the hero face?|horror A supernatural force|underworld An organized crime ring
Which plan would you like to see play out?|theft Pulling off a heist|vendetta Getting revenge
It’s movie night with friends. What do you suggest?|comedy A comedy|action An action movie
What brings history to life for you?|documentary A documentary with footage from the time|history A drama set in that era
Which idea makes you want to know more?|contact People meet aliens for the first time|perception Nothing in the world seems real
What keeps you coming back to a show?|mystery One big mystery I want to solve|drama The drama in the characters’ lives
Where would you like the story to take place?|western The American West|frontier Deep space
Which would you rather see on the big screen?|war A struggle to survive a war|journey A voyage that became a legend
Which animated movies would you try first?|fantasy Stories set in magical worlds|growing Stories about growing up
Who would you rather follow?|control Workers taking on a powerful company|society Workers paid less for doing the same job
You’re new to a genre. Where do you start?|popular The movies everyone knows and loves|mid Movies I’ve heard a little about
What sounds good for a quiet evening?|romance A love story|music A story about music
How would you rather follow a case?|investigation A fictional murder mystery|documentary A documentary about a real investigation
Which movie would you put on?|collapse People trying to survive a disaster|adventure A team setting off on an expedition
What would you try for a change?|animation An animated movie|world A movie in a language other than English
Which thriller would you choose?|perception Someone can’t trust their own memories|underworld A family runs an empire built on crime
Which era sounds good for movie night?|modern 2010 or later|nineties 1990 through 2009
You’ve just seen a movie you love. What’s next?|creator Another movie by the same director|genre Another movie in the same genre
Which sci-fi story would you pick?|time A time traveler stops their past self from leaving|frontier A crew sets off on a space mission
Who should the movie follow?|vendetta Someone out for revenge|investigation A detective determined to solve the case
Where would you look for a surprise?|gems Movies few people have heard of|seed Movies like an old favorite
Which show would you start tonight?|thriller A thriller that keeps me guessing|family A show the whole family can watch
""".strip().splitlines()


def question(line):
    prompt, a, b = line.split("|")
    return dict(prompt=prompt, left=a.split(" ", 1)[1], right=b.split(" ", 1)[1]), (a.split()[0], b.split()[0])


QUESTIONS, PAIRS = zip(*(question(line) for line in BANK))


def model(answers, level, scope, method="logistic"):
    pairs = []
    for i, (a, b) in enumerate(PAIRS[:level]):
        answer = answers.get(str(i))
        if answer in ("left", "right"):
            pairs.append((i, a, b) if answer == "left" else (i, b, a))
    return ChoiceModel(pairs, scope, method) if pairs else None
