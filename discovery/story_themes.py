"""Editorial premises backed by checked catalog facts or specific events in the plot.

The heading is a promise about every member. A genre narrows the audience
but never establishes a plot. Do not infer anything from a title or vector.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import re

from . import catalog_editions
from .story_collections import COLLECTIONS


@dataclass(frozen=True)
class Story:
    title: str
    genres: tuple[int, ...]
    cue: str
    facts: tuple[str, ...] = ()
    related: tuple[str, ...] = ()
    exclude: tuple[int, ...] = ()
    require: tuple[int, ...] = ()
    romance: bool = False
    direct_genre: bool = False
    medium: str = ""


# Each cue describes a person, event or situation in the opening of a
# synopsis. Facts are independently sufficient, exact library terms. Related
# headings reserve the same idea on other shelves and in later rotations.
STORIES = (
    Story("Something Is Wrong in This Town", (9648, 27),
          r"(?:in|to|from|residents of|people of|haunts|terrorizes|plagues|rocks) (?:a |an |the )?"
          r"(?:small|sleepy|quiet|isolated|remote|fictional|rural|seaside) (?:\w+ )?(?:town|village)"
          r"|(?:set in|takes place in|residents of|terrorizes|people of) the (?:town|village) of [\w'-]+",
          related=("Small-Town Mysteries",)),
    Story("Where Did They Go?", (9648, 53, 80, 27),
          r"(?:mysterious |sudden |unexplained )?disappearance of (?:a |the |his |her |their )?(?:\w+ ){0,2}"
          r"(?:girl|boy|teenager|child|children|wife|daughter|husband|woman|man|person|son|sister|brother)"
          r"|(?:go(?:es)?|went|gone|reported|go(?:es)? mysteriously) missing|unexplained disappearance"
          r"|(?:search|hunt|looking) for (?:a |the |his |her |their )?(?:missing|kidnapped|abducted) "
          r"(?:girl|boy|daughter|son|wife|husband|sister|brother|child|children|person|man|woman)"
          r"|(?:sister|brother|daughter|son|girl|boy|wife|husband|child|teenager|woman) (?:mysteriously )?"
          r"(?:disappears?|vanishes|is missing|is abducted|is kidnapped)"
          r"|missing (?:persons?|children|child|girl|boy|daughter|son|wife|husband|woman|teenager|sister|brother)"),
    Story("There's a Killer on the Loose", (9648, 53, 80, 27),
          r"serial (?:killer|murderer)s?|(?:string|series|spate) of (?:brutal |grisly )?(?:murders|killings)",
          ("serial killer", "serial killer film"), ("Serial Killers",)),
    Story("The Price of Getting Even", (28, 80, 53, 37, 10759, 18),
          r"(?:quest|out) for (?:revenge|vengeance)|(?:seek\w*|take\w*|seeks? to exact|exact\w*|plot\w*|want\w*) "
          r"(?:his |her |their |the )?(?:revenge|vengeance)|aveng(?:e|es|ing) (?:his|her|their|the)",
          ("revenge", "revenge film", "revenge series"), ("Tales of Revenge",)),
    Story("In the Company of Mobsters", (80, 53, 28, 18),
          r"mafia (?:family|boss|don|hitman)|gangsters?(?! film)|mobsters?|crime (?:boss|family|syndicate)"
          r"|drug (?:lords?|cartels?)|yakuza|mob boss",
          ("organized crime", "mafia film", "yakuza film", "drug cartel"),
          ("Inside Organized Crime",), (35,)),
    Story("Spies, Moles and Double Lives", (53, 80, 28, 10759, 18),
          r"espionage|double agent|undercover (?:cop|officer|agent|detective|operation)|goes undercover"
          r"|(?:soviet|american|british|russian|german|kgb|cia|professional|retired|former) (?:spies|spy)(?! satellite)",
          ("espionage", "spy film", "espionage television series", "spy fiction"),
          ("The World of Espionage", "Crime and Espionage")),
    Story("Pulling Off the Big Heist", (80, 28, 53),
          r"heists?|bank robbers?|(?:rob|robs|robbing) (?:a |the )?(?:bank|casino)",
          ("heist film", "heist", "caper film"), ("Heists and Capers", "Comedies About Heists")),
    Story("Crooks, Cops and Punchlines", (35,),
          r"thieves|crooks|bank robbers?|gangsters?(?! film)|heist|assassins?|hitm[ae]n|mobsters?|police detectives?|cops?",
          ("crime comedy film", "crime comedy", "buddy cop film", "heist film", "caper film"), require=(80,)),
    Story("See You in Court", (18, 80, 53),
          r"courtroom|criminal trial|(?:defen[cs]e|prosecuting) attorney|(?:trial|defen[cs]e) lawyer"
          r"|(?:stands?|on) trial for|trial of (?:a|an|the)",
          ("trial film", "courtroom drama", "legal drama", "legal thriller"),
          ("Courtroom Dramas", "Crime and the Courts", "Legal Dramas")),
    Story("We're Not Alone in the Universe", (878, 10765, 27, 12),
          r"extraterrestrial\w*|alien (?:life|species|race|creature|invasion|abduction|visitor|being|civilization)s?"
          r"|aliens|(?:invading|hostile) alien",
          ("extraterrestrial life", "alien invasion", "alien invasion film", "extraterrestrial beings"),
          ("Alien Invasions", "Science Fiction About Aliens")),
    Story("When the Timeline Breaks", (878, 10765, 14, 9648, 35),
          r"time[- ](?:travel\w*|loops?|machines?)|(?:sent|travel\w*|journeys?) back in time",
          ("time travel", "time loop", "time-travel film", "time-travel television program"),
          ("Time Travel and Time Loops", "Sci-Fi Adventures in Time")),
    Story("Through the Door to Another World", (10765, 14, 878, 16, 12, 10759),
          r"(?:parallel|alternate) (?:world|universe|reality|dimension)s?"
          r"|(?:transported|summoned|reincarnated|reborn|trapped|sent) (?:in|into|to) (?:a |an )?"
          r"(?:another|different|other|fantasy|magical|new) (?:world|universe|reality|dimension)",
          ("isekai", "parallel universe", "parallel universes"), ("Parallel Worlds",)),
    Story("A World You Wouldn't Want to Live In", (878, 10765, 28, 53),
          r"dystopian (?:future|society|world)|totalitarian (?:government|state|society|regime)",
          ("dystopian film", "dystopian television series", "dystopian fiction", "dystopia"),
          ("Dystopian Worlds", "Dystopian Sci-Fi", "Dystopian Anime", "Who Survives the End of the World?")),
    Story("Who Survives the End of the World?", (878, 10765, 27, 28, 10759, 18),
          r"post[- ]apocalyptic (?:future|world|wasteland|society|earth|america)|(?:survivors?|aftermath) of "
          r"(?:a |the )?(?:zombie apocalypse|nuclear holocaust|global apocalypse|apocalypse)",
          ("post-apocalyptic film", "post-apocalyptic television series", "post-apocalyptic fiction",
           "post-apocalyptic anime and manga"), ("Life After the Apocalypse", "Anime After the Apocalypse")),
    Story("The Dead Won't Stay Buried", (27, 878, 10765),
          r"zombies?(?! (?:horror )?film)|the undead|the living dead|dead (?:rise|come back to life)",
          ("zombie film", "zombie apocalypse", "zombie"), ("Zombie Horror", "Zombie Comedies")),
    Story("The Ghosts Are Still Here", (27, 9648, 14, 10765),
          r"ghosts(?! of (?:the |his |her )?past)|ghost of (?:a |the |his |her )?(?:dead|deceased|former|young|murdered)"
          r"|ghostly (?:figure|apparition|presence)|haunted (?:house|mansion|hotel|school|apartment|home)",
          ("ghost film", "ghost", "ghost story", "haunted house"), ("Ghosts and Hauntings",)),
    Story("School Days and Growing Pains", (35, 18, 16, 10749),
          r"(?:high|middle|boarding|secondary) school (?:students?|friends?|classmates?|seniors?|freshm[ae]n|boys?|girls?)"
          r"|(?:attend\w*|starts?|transfers? to|enroll\w* in) (?:a |an |the )?(?:high|middle|boarding|secondary) school",
          ("high school student", "middle school student", "school anime and manga", "school bullying"),
          ("School Life in Anime", "Comedies About Growing Up", "Coming of Age"), (27, 53, 80)),
    Story("Growing Up and Falling in Love", (10749, 35, 18, 16),
          r"first love|teenage (?:girl|boy|romance|love|couple)|(?:high school|college|university) students?"
          r"|childhood sweethearts|teenagers? (?:who|in love)|coming[- ]of[- ]age",
          ("high school student", "school anime and manga", "coming-of-age film", "teen film",
           "teen drama television", "coming-of-age television program", "coming-of-age anime and manga"),
          ("School Life in Anime", "School Days and Growing Pains", "Coming of Age"), (27, 53, 80), romance=True),
    Story("You Can't Pick Your Family", (18, 35),
          r"dysfunctional famil(?:y|ies)|(?:estranged|feuding) (?:siblings|brothers|sisters|father|mother|daughter|son|family)",
          ("dysfunctional family",), exclude=(27, 53, 80)),
    Story("Robots, Cyborgs and Artificial Minds", (878, 10765, 16),
          r"artificial intelligence|sentient (?:machine|computer|robot)|(?:service|solitary|mining|law enforcement) robot"
          r"|(?:builds|teaches|programs|befriends|invents|creates|repairs) (?:a |an |the )?(?:robot|android)"
          r"|(?:story of|follows|centers on|about) (?:a |an |the )?(?:\w+ ){0,2}(?:robot|android|cyborg)s?"
          r"|(?:robot|android|cyborg)s? (?:activates|rebels?|revolts?|becomes|learns|awakens)",
          ("artificial intelligence", "artificial intelligence in fiction", "android", "robot",
           "cyborg", "ai takeover"), ("Artificial Intelligence", "Artificial Minds")),
    Story("Prison Breaks and Hard Time", (80, 18, 53, 28),
          r"prison (?:break|escape|inmate|camp)|death row|behind bars|prisoners? of war"
          r"|(?:escapes? from|life in|inmates? in) (?:a |the )?(?:maximum-security )?prison",
          ("prison film", "prisoner of war film", "prison", "death row"), ("Prison Dramas",)),
    Story("When the Monsters Come Knocking", (27, 28, 878, 12, 10765),
          r"(?:sea|giant|huge|monstrous|massive|gigantic|prehistoric|colossal) (?:monsters?|creatures?|apes?|lizards?|sharks?)"
          r"|godzilla|giant mutant",
          ("monster film", "kaiju", "kaiju film"), ("Monster Movies",)),
    Story("Life in the Shadow of World War II", (36, 10752, 10768, 18),
          r"world war ii|second world war|world war two|world war 2|nazi[- ]occupied|nazi occupation|the holocaust",
          ("world war ii", "the holocaust"), ("Second World War",)),
    Story("A Murder to Solve", (9648, 80, 53),
          r"murder (?:mystery|investigation)|(?:investigat(?:es?|ing|ion)|solv(?:es?|ing)) [^.!?]{0,40}?"
          r"\b(?:murders?|killings?|homicide)",
          ("whodunit", "whodunnit", "murder mystery"), ("Investigating a Death", "There's a Killer on the Loose")),
    Story("Love That Defies the Laws of Nature", (10749, 14, 10765, 878, 35, 18),
          r"time[- ](?:travel\w*|loops?|machines?)|magic(?:al)? (?:powers?|spells?|world|curse)"
          r"|immortality|reincarnat(?:ion|ed)|parallel (?:world|universe)s?|body swap|vampires?|werewolves",
          ("time travel", "time loop", "time-travel film", "time-travel television program", "ghost film",
           "reincarnation", "body swap", "vampire film", "cinematic fairy tale", "immortality"),
          ("When the Timeline Breaks", "Time Travel and Time Loops"), (27, 53, 80), romance=True),
    Story("The Funny Side of the Afterlife", (35,),
          r"vampires?|zombies?(?! (?:horror )?film)|ghosts|undead|living dead|afterlife|back from the dead",
          ("vampire film", "vampire", "ghost film", "zombie film", "ghost story", "zombie", "afterlife"),
          ("The Dead Won't Stay Buried", "The Ghosts Are Still Here", "Zombie Comedies")),
    Story("Nobody Warned Me About Growing Up", (18, 35, 16),
          r"coming[- ]of[- ]age|(?:follows|centers on|about) (?:the lives of )?(?:a |an |the )?(?:group of )?"
          r"(?:teenagers?|adolescents?|teenage (?:boy|girl|friends))",
          ("teen film", "coming-of-age film", "teen drama television", "teen sitcom",
           "coming-of-age television program", "coming-of-age anime and manga"),
          ("Coming of Age", "Comedies About Growing Up", "School Days and Growing Pains"),
          (27, 53, 80, 10752, 10768)),
    Story("Life After Losing Someone", (18, 10749),
          r"(?:after|following) (?:the death of (?:his|her|their)|(?:his|her|their) "
          r"(?:mother|father|daughter|son|husband|wife|parents?|brother|sister) dies?)"
          r"|grieving (?:mother|father|widow|family)|recently widowed",
          ("mourning", "grief", "bereavement", "parental death", "death of a parent"),
          exclude=(27, 53, 80, 10752, 10768)),
    Story("For Better or Worse", (18, 35, 10749),
          r"arranged marriage|marriage (?:of|between|falls apart|is|breaks)|married couple|newlyweds|troubled marriage"
          r"|married life|unfaithful (?:wife|husband)|marital (?:crisis|problems|troubles)|(?:husband|wife) leaves (?:him|her)",
          ("marriage", "married couple", "marital infidelity", "divorce"), exclude=(27, 53, 80)),
    Story("A Long Way From Earth", (878, 10765, 12, 16),
          r"astronauts?|cosmonauts?|starships?|spacecraft|space (?:station|exploration|shuttle|mission|travel)"
          r"|interstellar (?:journey|travel|voyage)|(?:aboard|on) (?:a |the )?spaceship|spaceship crew"
          r"|(?:alien|remote|distant|uninhabited) planet|(?:on|to) mars|travels? (?:across|through) the galaxy",
          ("space opera", "space exploration", "interstellar travel", "space travel", "spaceflight",
           "space colonization", "space station", "mars"), ("Science Fiction in Space", "Space Opera", "Space Operas")),
    Story("The Trouble With Superpowers", (878, 10765, 28, 10759, 16),
          r"superpowers?|superhuman (?:speed|strength|abilities)|superheroes|psychic powers|telekinesis"
          r"|(?:develops?|gains?|possesses?|discovers?) (?:extraordinary|supernatural|special) (?:powers|abilities)",
          ("superhero film", "superhero television series", "superpowers", "psychic powers", "psychokinesis"),
          ("Superheroes in Action",)),
    Story("When the Supernatural Moves In", (10765, 14, 9648, 27),
          r"supernatural (?:creatures?|phenomena|events?|afflictions?|beings?|powers?|abilit(?:y|ies))"
          r"|paranormal (?:phenomena|events?|circumstances|activities)|werewolves|witches|vampires?|demons?"
          r"|half[- ]witch|ghosts(?! of (?:the |his |her )?past)",
          ("supernatural television series", "supernatural anime and manga", "paranormal television program",
           "werewolf television program", "vampire television program", "vampire film", "supernatural horror film"),
          ("Supernatural Series", "Supernatural Horror", "Vampires", "The Ghosts Are Still Here")),
    Story("Can You Trust Your Memories?", (878, 10765, 18, 9648, 53),
          r"(?:no|lost|loses|lost his|loses her|without|little|erased|wiped) memory(?! (?:chip|card|stick|drive))"
          r"|memory (?:loss|erasure)|amnesia|(?:false|implanted|erased|repressed|fragmented) memories"
          r"|memories (?:of [^.!?]{1,26} )?(?:(?:are|were|have been) )?(?:erased|wiped|implanted)"
          r"|(?:absorbing|manipulat\w*|splits|access\w*) (?:their|his|her|a person's) memories",
          ("amnesia", "memory loss", "false memory", "memory erasure")),
    Story("Funny Until It Hurts", (35,),
          r"satir(?:e|es|ical|izes|ises)|black comedy|dark comedy|tragicomedy",
          ("black comedy", "black comedy film", "black comedy television series", "tragicomedy", "satire",
           "satirical film", "satirical television series", "political satire"),
          ("Dark Comedies", "Comedy With a Dark Side", "Satire and Parody"), (10751, 10762)),
    Story("With Friends Like These", (35,),
          r"(?:best|childhood|close|lifelong|longtime|long-time|two|three|four|group of) friends"
          r"|(?:lifelong|childhood) best friend|friendship between|whose best friend",
          ("buddy film", "buddy comedy film", "female buddy film", "buddy cop film", "friendship"),
          ("Buddy Comedies", "Buddy Movies")),
    Story("Catching Feelings", (35, 10749, 18),
          r"fall(?:s|ing|en)? in love|in love with|romantically involved|love story (?:of|between)"
          r"|(?:has|develops) a crush on|unrequited love|love triangle",
          ("unrequited love", "love triangle", "first love", "falling in love"),
          ("Growing Up and Falling in Love", "Comedies About Love and Dating", "Romantic Comedies"), (27, 53, 80)),
    Story("Will They Make It to the Altar?", (35, 10749, 18),
          r"wedding|bridesmaids?|groomsmen|bride[- ]to[- ]be|engaged to|proposes to"
          r"|arranged marriage|(?:set|about|going|plans?|wants?|agrees?|forced) to marry",
          ("wedding", "arranged marriage"), ("For Better or Worse",), (27, 53, 80)),

    # Frontiers, wars, public life and reporting.
    Story("Lawmen, Outlaws and Hired Guns", (37,),
          r"sheriffs?|deputy marshal|u\.s\. marshal|outlaws?|lawmen|lawman|gunslingers?|gunfighters?"
          r"|bounty hunters?|bandits?|train robbers?|hired guns?"),
    Story("Life on the Range", (37,),
          r"ranch(?:er|ers|es|ing)?|cowboys?|cattle (?:drive|baron|ranch|herd)|cattlemen|homesteaders?",
          ("cattle ranch", "cowboy", "rancher")),
    Story("After the Guns Fell Silent", (37, 36, 18, 10752, 10768),
          r"war veterans?|(?:after|following|aftermath of|end of) (?:the )?(?:american civil war|world war (?:i|ii|one|two)"
          r"|second world war|first world war|vietnam war|korean war)|(?:soldier|veteran) (?:returns|comes) home"
          r"|post[- ]war (?:germany|france|britain|japan|korea|europe|italy)|returning (?:home )?from (?:the )?war",
          ("war veteran", "postwar period", "aftermath of world war ii")),
    Story("On the Front Lines", (10752, 10768, 36),
          r"front lines?|infantry(?:men|man)?|trenches|(?:army|military|marine) (?:platoon|unit|squad)"
          r"|(?:battle|siege|invasion) of (?!the bands)[\w'-]+|(?:american|german|french|soviet|british|japanese|korean) soldiers?",
          ("trench warfare", "combat film", "infantry", "normandy landings", "battle of stalingrad")),
    Story("A World Divided by the Cold War", (36, 10752, 10768, 53, 18, 99),
          r"cold war(?! film)|berlin wall|iron curtain|cuban missile crisis|east german secret police|stasi officer",
          ("cold war", "berlin wall", "cuban missile crisis"), ("Cold War Thrillers",)),
    Story("Who Gets the Crown?", (36, 10768, 18, 14, 10765),
          r"heir to (?:the |his |her )?(?:\w+ )?throne|(?:claim|take|seize|ascend|inherit|reclaim|usurp)\w* the throne"
          r"|(?:royal|imperial) succession|crown prince(?:ss)?|(?:king|emperor) dies|fight for the throne",
          ("succession to the throne", "war of succession")),
    Story("Behind Palace Doors", (18, 36, 10768, 10765),
          r"(?:royal|imperial) (?:court|palace|household|family|concubine)|joseon (?:king|prince|court|palace)"
          r"|queen consort|(?:king|queen|empress|crown prince) of (?:england|scotland|france|joseon|goryeo|spain)",
          ("royal family", "imperial court", "royal court"), ("Who Gets the Crown?",)),
    Story("The Price of Power", (53, 10768, 18, 36, 80),
          r"political (?:corruption|scandal|conspiracy|intrigue|ambition)|corrupt (?:politician|senator|mayor|minister|governor)"
          r"|presidential (?:campaign|election|candidate)|military coup|coup d['’]état|(?:running|runs) for president",
          ("political corruption", "political scandal", "coup d'état", "election campaign")),
    Story("Inside the White House", (53, 10768, 18, 36, 28),
          r"president of the united states|(?:u\.s\.|american|united states) president|white house (?:staff|aide|press|chief)"
          r"|(?:attack|siege) on the white house",
          ("president of the united states", "white house"), ("The Price of Power",)),
    Story("Chasing the Story", (18, 53, 80, 9648, 10768, 99),
          r"(?:investigative|newspaper|television|tv|radio|political|crime|local|young|veteran|american|war) "
          r"(?:reporter|journalist|correspondent)s?|(?:reporter|journalist)s? (?:who|investigat\w*|discovers?|cover\w*|uncovers?|named|for)"
          r"|(?:newsroom|newspaper editor|war correspondent)",
          ("journalism", "investigative journalism", "journalist", "newspaper reporter")),
    Story("The Story Behind the Headlines", (99,),
          r"massacre|mass killings|genocides?|(?:fraud|murder) (?:trial|conviction)|political scandal|"
          r"terrorist attacks?|september 11 attacks|world trade center|wikileaks|(?:was|were) murdered|wrongful conviction",
          ("true crime", "true crime documentary", "massacre", "september 11 attacks", "genocide", "political scandal")),
    Story("War Through a Documentary Lens", (99,),
          r"(?:wartime|war|combat) footage|(?:first|second) world war|world war (?:i|ii|one|two|1|2)"
          r"|(?:american civil|vietnam|korean|iraq|gulf|civil) war|nazi germany|the holocaust|auschwitz",
          ("war documentary", "world war i", "world war ii", "the holocaust", "vietnam war", "american civil war"),
          ("Life in the Shadow of World War II",)),
    Story("On Tour and On Stage", (99, 10402),
          r"concerts?|(?:on|during|world|concert) tour|(?:concert|live) performances?|band on and off stage"
          r"|(?:touring|performs?) with (?:his|her|the) band",
          ("concert film", "concert tour", "live album", "concert")),
    Story("A Life in Music", (99, 10402, 18),
          r"(?:life|career|rise|story|journey|biography) of (?:the |a |an )?(?:\w+ ){0,3}(?:singer|musician|band|composer|rapper|pianist)"
          r"|(?:aspiring|struggling|famous|talented|young|former|professional|legendary) (?:singer|musician|rapper|pianist|guitarist|composer)"
          r"|(?:forms?|joins?|starts?) (?:a |an |the )?(?:rock |jazz |punk )?band",
          ("music documentary film", "rockumentary", "musical biographical film", "musician", "singer-songwriter")),
    Story("The People Behind the Camera", (99, 18, 35),
          r"(?:film|movie) (?:director|producer|crew)|(?:aspiring|struggling|young|famous) (?:filmmaker|director|screenwriter)"
          r"|cast and crew of|(?:making|production) of (?:a |an )(?:\w+ )?(?:movie|film)",
          ("filmmaking", "film director", "making-of", "film industry", "film production"), ("Documentaries About Film",), exclude=(27, 53, 80)),
    Story("Out in the Wild", (99,),
          r"(?:wildlife|nature) (?:documentary|photograph\w*|series)|natural habitats?|diversity of life|natural world"
          r"|animal kingdom|life on earth|endangered species|(?:wild|marine) animals",
          ("nature documentary", "wildlife documentary", "wildlife", "natural history")),
    # A job, an obsession, or a second chance.
    Story("Life on the Ward", (18, 35),
          r"(?:hospital ward|medical interns?|surgical residents?|hospital staff|team of doctors|(?:doctors?|nurses?|surgeons?) (?:at|in|who work\w* at) (?:a |the )?(?:\w+ )?hospital)",
          ("medical drama", "medical television series", "hospital", "medical comedy"),
          ("Medical Dramas",), (27, 53, 80)),
    Story("Another Day at the Office", (35, 18),
          r"(?:office workers?|office employees?|co[- ]workers?|office politics|workplace (?:comedy|sitcom|romance))"
          r"|(?:staff|employees) (?:at|of) (?:a |the |an )?(?:\w+ ){0,2}(?:company|office|corporation|agency|firm)",
          ("workplace comedy", "workplace sitcom", "office worker", "office romance"), exclude=(27, 53, 80)),
    Story("What's Cooking?", (35, 18, 10751, 16, 99),
          r"(?:head|sous|young|aspiring|famous|talented|professional|former) chef|chef (?:who|at|named|in)|culinary (?:school|arts)"
          r"|(?:runs?|opens?|owns?|works? (?:in|at)|saves?|inherits?) (?:a |an |the |his |her )?(?:\w+ ){0,2}(?:restaurant|bakery|diner)",
          ("cooking", "chef", "cooking anime and manga", "food film", "culinary arts"), exclude=(27, 53, 80)),
    Story("Everything to Play For", (18, 35, 16, 10759, 99, 10751),
          r"(?:baseball|basketball|soccer|football|volleyball|hockey|rugby|tennis|cricket) (?:players?|teams?|clubs?|coaches?|star)"
          r"|professional athlete|olympic (?:games|athlete|champion)|sports team|(?:train\w*|compete\w*) for the olympics",
          ("sport film", "sports film", "sports drama", "sports anime and manga", "spokon", "sports documentary"),
          ("Sports Dramas", "Sports Anime", "Sports Documentaries"), (27, 80, 53)),
    Story("Back in the Ring", (28, 18, 99, 16),
          r"(?:former|professional|retired|amateur|young|heavyweight|aspiring) boxer|boxing (?:match|ring|gym|champion|career|coach)"
          r"|(?:mixed martial arts|mma) fighter|world heavyweight champion|professional wrestling",
          ("boxing", "boxing film", "professional wrestling", "mixed martial arts", "boxing anime and manga")),
    Story("Life in the Fast Lane", (28, 18, 99, 16, 12),
          r"race ?car drivers?|street rac(?:ing|ers?)|racing drivers?|formula (?:one|1)|nascar|motor racing|car rac(?:ing|ers?)"
          r"|(?:illegal|underground|professional) (?:car |street )?races?",
          ("auto racing", "motorsport", "street racing", "auto racing film", "formula one")),
    Story("Life in the Spotlight", (18, 35, 10402, 16),
          r"(?:make it as an?|follows an?|follows|life of an?|becomes? an?) (?:struggling |aspiring |successful |teenage )?(?:actor|actress)"
          r"|(?:stage|screen|television|teenage|child|supporting) (?:actor|actress)(?! (?:award|nomination))"
          r"|(?:aspiring|struggling) (?:\w+ )?(?:actor|actress)|"
          r"rise to (?:fame|stardom)|(?:pop|rock|movie|film) (?:star|idol)s?|becomes? (?:a |an )?(?:\w+ )?celebrity"
          r"|celebrity (?:life|status)|entertainment industry|idol (?:group|career)|k[- ]pop idols?",
          ("celebrity", "fame", "idol anime and manga", "japanese idol"), exclude=(27, 53, 80)),

    # Family, animation and fantasy. Keep the audience boundary independent
    # of a subject such as magic or animals that also appears in adult films.
    Story("Once Upon a Kingdom", (10751, 14, 16, 10765),
          r"princess(?:es)?|prince of (?:a |the )?\w+|(?:his|her|their|magical|enchanted|fairytale) kingdom"
          r"|(?:young|handsome|cursed|charming) prince|fairy godmother|evil queen|royal castle",
          ("cinematic fairy tale", "fairy tale film", "princess", "fairy tale", "fairytale film"),
          ("Family Fairy Tales", "Who Gets the Crown?", "Behind Palace Doors")),
    Story("A Little Bit of Magic", (10751, 10762, 16, 14, 10765),
          r"magical (?:powers?|abilit\w*|creatures?|world|girl|school|objects?|forest|kingdom|land|adventure|book|beings?)"
          r"|magic (?:powers?|spell|wand|school|academy|kingdom|system|users?)|sorcerers?|sorceress|wizards?|fairies|genies?"
          r"|(?:learn|study|use|practice|practise|wield)\w* magic|casts? a spell|enchanted (?:forest|castle|kingdom)",
          ("magic", "wizard", "magician", "witchcraft", "magical girl anime and manga"), exclude=(27, 53, 80)),
    Story("Here Be Dragons", (10751, 14, 16, 10765, 12, 10759),
          r"dragons(?! (?:team|club|film|series))|(?:a|the|his|her|last|young|ancient|fire[- ]breathing) dragon(?! (?:ball|boat|tattoo))"
          r"|dragon (?:slayer|rider|hunter|king|egg)s?",
          ("dragon", "dragons", "dragon slayer")),
    Story("A Spell That Needs Breaking", (14, 10751, 10765, 16, 12),
          r"break (?:a|the|his|her|their) (?:\w+ )?(?:curse|spell)|(?:placed|puts?) (?:a |under a )?(?:curse|spell) on"
          r"|cursed (?:by|to|with)|(?:witch|wizard|sorceress) (?:who )?curses|(?:turned|transformed) into (?:a |an )?(?:beast|frog|cat|bear|pig)",
          ("curse", "magic spell"), exclude=(27, 53, 80)),
    Story("The World on Four Paws", (10751, 10762, 16, 12),
          r"(?:talking|stray|domestic|anthropomorphic|young|loyal|little|lost|wild|abandoned) "
          r"(?:puppy|kitten|cat|dog|lion|wolf|fox|tiger|bear|rabbit|panda|mouse|squirrel|hamster)"
          r"|(?:cat|dog|lion|wolf|fox|rabbit|bear|mouse|panda) (?:named|called|who|cub)|(?:pack of wolves|litter of puppies)",
          ("cat", "dog", "lion", "rabbit", "tiger", "fox", "wolf", "brown bear"), exclude=(27, 53, 80)),
    Story("All Creatures Great and Small", (10751, 10762, 16),
          r"(?:talking|anthropomorphic|farm|wild|woodland|jungle|zoo|forest|domestic) animals?"
          r"|(?:duck|penguin|parrot|dolphin|fish|elephant|horse|pony|lion|bird|monkey|pig|whale|rabbit|mouse|dog|cat|fox|bear|wolf) (?:who|named|called|family)"
          r"|(?:a|an|young|talking|anthropomorphic|little) (?:elephant|horse|pony|penguin|panda|mammoth|squirrel|monkey|fish|rabbit|bee|lion|raccoon|zebra)",
          ("talking animal", "anthropomorphic animal", "animal", "dog", "cat", "bird", "horse", "fish", "zoo"),
          ("The World on Four Paws",), (27, 53, 80)),
    Story("In the Company of Dinosaurs", (10751, 16, 878, 12, 10759, 99),
          r"dinosaurs?|tyrannosaurus|triceratops|velociraptors?|prehistoric (?:world|times|earth|creatures|animals)",
          ("dinosaurs", "dinosaur film")),
    Story("Under the Waves", (10751, 16, 12, 14, 878, 99),
          r"underwater (?:city|kingdom|world|civilization|base|station|facility|adventure|expedition)|mermaids?|merman"
          r"|(?:deep[- ]sea|ocean) (?:divers?|exploration|floor|depths|creatures|explorer)|submarines?|coral reef|under the sea",
          ("mermaid", "underwater", "undersea exploration", "submarine film", "marine life")),
    Story("A Song for Every Occasion", (10751, 16, 14, 35, 10402, 10749),
          r"animated musical|musical (?:fantasy|comedy|romance|adventure|drama|film)|broadway musical|stage musical",
          ("musical film", "musical comedy", "animated musical film", "musical television series"),
          ("Animated Musicals", "Musical Comedies"), (27, 53, 80)),
    Story("It's That Time of Year Again", (10751, 10762, 35, 10749, 14, 16),
          r"christmas (?:eve|day|morning|season|holidays?|spirit|party|tree)|santa claus|(?:on|before|for|during|at) christmas"
          r"|(?:on|for|at) thanksgiving",
          ("christmas", "christmas film", "christmas television special", "thanksgiving"), exclude=(27, 53, 80)),
    Story("Brothers and Sisters", (10751, 35, 18, 16, 12),
          r"(?:two|three|four|five|twin|estranged|quarreling|rival) (?:siblings|sisters|brothers)|siblings (?:who|named)"
          r"|brother and sister|sister and brother|(?:with|and) (?:his|her) (?:older|younger|twin|little) (?:sister|brother)"
          r"|sibling rivalry",
          ("sibling relationship", "sibling rivalry", "siblings", "twin", "twins"), exclude=(27, 53, 80)),
    Story("Where Are the Grown-Ups?", (10751, 16, 12, 35),
          r"(?:group|gang|band|pair|trio) of (?:young |school )?(?:kids|children|boys|girls)|(?:two|three|four|five|six) "
          r"(?:children|kids|young friends|schoolchildren)|(?:young|little|an) orphan|orphanage|home alone",
          ("orphan", "orphanage", "street children"), exclude=(27, 53, 80)),
    Story("The Long Way Home", (10751, 16, 12, 10759, 10765, 14, 18, 878),
          r"(?:find\w*|make\w*|fight\w*|navigate\w*) (?:their|his|her|its) way (?:back )?home|(?:journey|voyage|way) back (?:home|to (?:earth|their home|his home|her home))"
          r"|(?:trying|tries|attempts?|struggles?|wants?|must|hopes?) (?:to )?(?:get|return|go) (?:back )?home"
          r"|(?:return|go back) to (?:her|his|their) (?:own|original) world"),
    Story("In Search of Lost Treasure", (12, 14, 28, 10759, 10751, 16),
          r"treasure (?:map|hunter|hunt)s?|(?:hidden|lost|buried|legendary|sunken|ancient|pirate) treasure"
          r"|(?:search|hunt|quest) for (?:a |the )?(?:lost |legendary |ancient )?(?:treasure|gold|artifact|artefact|relic)",
          ("treasure hunt film", "treasure hunting", "treasure hunt", "treasure hunter")),
    Story("Trouble on the High Seas", (12, 28, 14, 10759, 10751, 16),
          r"pirates?(?! (?:radio|software|video))|buccaneers?|naval (?:captain|officer|battle)|shipwrecked|mutiny aboard"
          r"|(?:sailing|aboard) (?:a |the )?(?:pirate |sailing |merchant |naval )?(?:ship|vessel|frigate|warship)",
          ("sea piracy", "pirate film", "shipwreck", "naval warfare")),
    Story("Stranded Far From Help", (12, 18, 878, 53, 10759, 10765, 27),
          r"stranded (?:on|in|at|after|alone)|shipwrecked|marooned|(?:crash|crash[- ]land)\w* (?:on|in) (?:a |an |the )?(?:remote|deserted|uninhabited|isolated|alien)"
          r"|survivors? of (?:a |the )?(?:plane crash|shipwreck|air crash)|(?:trapped|lost) in the wilderness",
          ("castaway", "marooning", "shipwreck"), ("Trouble on the High Seas",)),
    Story("The Quest Begins", (12, 14, 10759, 10765, 16, 10751),
          r"(?:embark\w*|set\w* out|go(?:es)?|sent|send\w*|depart\w*) (?:together )?on (?:a |an |the )?(?:\w+ ){0,2}(?:quest|journey|expedition|adventure)"
          r"|(?:epic|dangerous|perilous|magical|extraordinary) (?:journey|quest|adventure)|(?:on|in) (?:a |his |her |their )?quest to (?:find|save|rescue|recover|locate|defeat|destroy|restore)",
          ("quest", "quest fantasy", "hero's journey")),
    # Anime, martial arts and games.
    Story("Mecha and Giant Robots", (16, 878, 10765, 10759, 28),
          r"giant (?:robots?|mech\w*)|(?:mecha|robot|gundam|mobile suit) pilots?|pilot\w* (?:a |the )?(?:giant robot|mecha|mobile suit|gundam)"
          r"|mobile suits?",
          ("mecha", "mecha anime and manga", "giant robot"), ("Mecha Anime", "Robots, Cyborgs and Artificial Minds")),
    Story("After the Last School Bell", (16, 35, 18, 10765),
          r"(?:high school|school|after[- ]school|sports|literature|music|drama|art|tennis|swimming|basketball|volleyball|baseball) club"
          r"|(?:joins?|form\w*|starts?) (?:her |his |the |a )?(?:\w+ ){0,2}(?:school club|student council)|student council president"
          r"|(?:after[- ]school|extracurricular) activities",
          ("school club", "student council"), ("School Days and Growing Pains", "School Life in Anime"), (27, 53, 80)),
    Story("The Magic of Ordinary Days", (16, 35, 18),
          r"slice[- ]of[- ]life|(?:ordinary|uneventful|quiet) (?:daily |everyday )?(?:life|lives) of",
          ("slice of life", "slice of life anime and manga", "iyashikei"),
          ("Slice-of-Life Anime",), (27, 53, 80, 10752, 10768)),
    Story("Magical Girls to the Rescue", (16, 10765, 10759, 14),
          r"magical girls?|magical girl warriors?|(?:transforms?|transforming) into (?:a )?(?:magical girl|sailor guardian)",
          ("magical girl anime and manga", "magical girl"), ("A Little Bit of Magic", "Magical Girl Anime")),
    Story("A Second Life in Another World", (16, 10765, 14, 10759),
          r"(?:reincarnated|reborn) (?:as|in|into) (?:a |an |the |another )?(?:\w+ ){0,2}(?:world|fantasy|prince|villainess|monster|noble|slime|hero|demon)"
          r"|(?:dies|death)[^.!?]{0,60}(?:another world|fantasy world|different world)",
          related=("Through the Door to Another World", "Parallel Worlds")),
    Story("Samurai and Wandering Swordsmen", (28, 12, 18, 16, 10759, 36),
          r"samurai|r[oō]nin|sh[oō]gun(?:ate)?|swordsman (?:who|named)|(?:wandering|master|legendary|blind) swordsman",
          ("samurai cinema", "samurai", "chanbara", "rōnin"), ("Samurai Movies",)),
    Story("The Art of the Fight", (28, 10759, 16, 12),
          r"martial (?:arts?|artists?)|kung fu|karate|taekwondo|jiu[- ]jitsu|shaolin (?:monk|temple)|muay thai|wing chun",
          ("martial arts film", "martial arts", "kung fu film", "martial arts anime and manga", "wuxia"),
          ("Martial Arts", "Martial Arts Movies", "Back in the Ring")),
    Story("Trapped in the Game", (16, 10765, 878, 10759, 28, 12),
          r"(?:trapped|transported|stuck|pulled|sucked) (?:in|into|inside) (?:a |an |the )?(?:\w+ ){0,3}(?:game|mmorpg|virtual world)"
          r"|death game|(?:forced|compelled) to (?:participate|compete|play|take part) in (?:a |an |the )?(?:deadly|lethal|survival) (?:game|contest)",
          ("death game", "trapped in a video game")),

    # Fear, suspense and the cost of a bad decision.
    Story("Nobody Sleeps Well in This House", (27, 9648, 53),
          r"haunted (?:house|home|mansion|estate|manor)|(?:move\w*|settle\w*) (?:in|into|to) (?:a |an |their |the )?(?:\w+ ){0,2}(?:house|home|apartment|mansion|farmhouse)"
          r"|(?:family|couple) (?:who )?(?:buys?|inherits?|rents?) (?:a |an |the )?(?:\w+ ){0,2}(?:house|home|mansion)|(?:isolated|secluded|remote|abandoned) (?:house|mansion|cabin|farmhouse)",
          ("haunted house", "haunted house film", "home invasion film", "home invasion"),
          ("The Ghosts Are Still Here",), require=(27,)),
    Story("Don't Go Into the Woods", (27, 53),
          r"(?:into|through|in|to) (?:a |the )?(?:dense |dark |remote |nearby )?(?:woods|forest|wilderness)"
          r"|(?:summer|sleepaway) camp|camping trip|(?:remote|isolated|lakeside|secluded|woodland) cabin|cabin in (?:the )?woods",
          ("summer camp", "camping", "forest"), require=(27,)),
    Story("Something Under the Skin", (27, 878),
          r"body horror|(?:horrif\w*|grotesque|physical) (?:mutation|transformation)|mutating (?:virus|parasite)|parasitic (?:creature|organism)"
          r"|(?:body|skin) (?:begins|starts) to (?:change|mutate|decay|decompose|rot)",
          ("body horror", "body horror film", "body horror fiction"), ("Body Horror and Splatter Films",)),
    Story("Evil Has a Hold on Them", (27, 9648, 10765),
          r"(?:demonic|demon|spirit) possession|exorcis[tm]s?|possessed by (?:a |an |the )?(?:\w+ )?(?:spirit|demon|devil|entity)"
          r"|(?:satanic|demonic|occult) (?:cult|ritual|worship)|(?:summon\w*|unleash\w*) (?:a |an |the )?(?:demon|evil spirit)",
          ("demonic possession", "exorcism", "satanic film", "demon", "satanism")),
    Story("Thirst for Blood", (27, 10765, 14, 16),
          r"vampires?|vampirism|bloodsucker|vampiric (?:curse|creatures?)",
          ("vampire", "vampire film", "vampire anime and manga", "vampire television program"),
          ("When the Supernatural Moves In", "Vampires", "The Funny Side of the Afterlife")),
    Story("Someone Left the Camera Running", (27, 9648, 53),
          r"found[- ]footage|recovered footage|footage (?:recovered|found|discovered)|(?:video|camera) recordings? of (?:the )?missing",
          ("found footage film", "found footage horror film"), ("Found Footage Horror",)),
    Story("What the Yearbook Left Out", (27, 9648, 53),
          r"(?:high|middle|boarding|secondary) school (?:classmates?|students?|girls?|boys?|seniors?|teachers?)"
          r"|(?:classmates|students) at (?:a |an |the )?(?:\w+ )?(?:school|academy|college)|(?:haunted|private|boarding) school",
          ("high school student", "school bullying", "school anime and manga"), ("School Days and Growing Pains", "School Life in Anime")),
    Story("An Outbreak Begins", (878, 27, 53, 10765, 18),
          r"(?:deadly|lethal|contagious|mysterious|mutant|killer|airborne|infectious|zombie|unknown) (?:virus|disease|infection|pathogen)"
          r"|(?:global|worldwide|viral|zombie|deadly) (?:pandemic|outbreak|epidemic)|(?:virus|plague|disease) (?:that |has )?(?:kill\w*|spread\w*|wipe\w*)",
          ("epidemic", "pandemic", "viral outbreak", "plague", "virus"), ("The Dead Won't Stay Buried",)),
    Story("One More Bet", (18, 80, 53, 35),
          r"gambl(?:ing|er|ers)|poker (?:game|table|tournament|players?)|(?:high[- ]stakes|illegal) (?:bets?|poker|casino)|bookie|bets? (?:on|his|her) (?:horses|life savings|sports)",
          ("gambling", "gambling film", "poker", "sports betting")),
    Story("Badges and Broken Trust", (53, 80, 28, 18),
          r"corrupt (?:police|cops?|detectives?|officers?)|crooked (?:cops?|detectives?|officers?)|dirty (?:cops?|police)|police (?:corruption|brutality|misconduct)"
          r"|police (?:officer|detective) (?:who )?(?:takes bribes|is corrupt)",
          ("police corruption", "police brutality", "police misconduct")),
    Story("Killing for a Living", (80, 28, 53, 10759),
          r"hitm[ae]n|hit ?wom[ae]n|contract (?:killer|killing)s?|(?:former|retired|professional|elite|hired|trained|deadly|female|master) assassins?"
          r"|(?:hired|paid|contracted) to (?:kill|assassinate)|assassin (?:who|named|for|is hired|working)",
          ("assassin", "hitman", "assassin film", "contract killing"), exclude=(35,)),
    Story("Justice in Their Own Hands", (28, 80, 53, 10759, 18),
          r"vigilantes?|vigilantism|take\w* (?:the law|justice) into (?:his|her|their) own hands",
          ("vigilante film", "vigilantism", "vigilante", "vigilante television series"),
          ("The Price of Getting Even",)),
    Story("Wrongfully Accused", (18, 80, 53, 9648, 28),
          r"(?:wrongly|wrongfully|falsely|unjustly) (?:accused|convicted|imprisoned|arrested|sentenced|charged)"
          r"|framed for (?:a |the |an |his |her )?(?:\w+ ){0,2}(?:murder|crime|death|robbery)|crime (?:he|she|they) (?:did not|didn't|never) commit",
          ("miscarriage of justice", "wrongful conviction", "false accusation")),
    Story("On the Run", (28, 80, 53, 18, 12, 10759),
          r"(?:go\w*|is|are|forced|couple|fugitives?|criminals?) on the run|on the run from|(?:escaped|fugitive) (?:convicts?|prisoners?|criminals?)"
          r"|(?:flee\w*|evad\w*) (?:the )?(?:law|authorities|police|fbi)|(?:a|two|becomes? a) fugitives?",
          ("fugitive", "manhunt", "fugitives"), ("Prison Breaks and Hard Time",)),
    Story("Taken Hostage", (28, 80, 53, 9648),
          r"hostages?|ransom (?:money|demand|note|payment)|(?:for|demands?|pay) (?:a |the )?ransom|kidnap\w* (?:his|her|their|a|the) (?:\w+ )?(?:daughter|son|child|wife|family|girl|boy|woman)",
          ("kidnapping", "hostage", "hostage taking", "ransom"), ("Where Did They Go?",)),
    # The film procedural tag is also assigned to gangster biographies.
    # Require an investigator or another case-specific classification.
    Story("Working the Case", (80, 9648, 53),
          r"police procedural|(?:homicide|police|private) detectives?|detectives? (?:who |assigned to )?(?:investigat\w*|work\w*|solve\w*|track\w*|hunt\w*|pursue\w*)"
          r"|(?:criminal|police|murder|homicide) investigation|private investigators?",
          ("police procedural", "detective film", "detective television series", "detective fiction"),
          ("Police Procedurals", "Detectives on the Case", "A Murder to Solve", "Investigating a Death")),
    Story("Inside the Drug Trade", (80, 53, 18, 28),
          r"drug (?:traffick\w*|cartels?|lords?|dealers?|trade|smuggl\w*|empire|kingpins?|ring)|(?:cocaine|heroin|methamphetamine|meth) (?:dealers?|traffick\w*|trade|business|smuggl\w*|empire|lab)"
          r"|narcotics (?:trade|trafficking|dealers?)",
          ("drug trafficking", "drug cartel", "illegal drug trade", "drug dealer"), ("In the Company of Mobsters",)),
    # Speculative fiction and disasters.
    Story("Living Through Someone Else's Eyes", (878, 10765, 35, 14, 16),
          r"(?:switch|swap|exchange)\w* (?:their )?bodies|(?:body|mind)[- ]swap|(?:trapped|wakes? up) in (?:someone else's|another person's|another man's|another woman's) body"
          r"|(?:consciousness|mind) (?:is )?transferred (?:to|into) (?:another|the body)",
          ("body swap", "body swap film", "body swapping", "mind uploading")),
    Story("Which World Is Real?", (878, 10765, 16, 9648, 53),
          r"simulated (?:world|reality|universe)|virtual (?:reality|world|universe)|computer[- ]generated (?:world|reality|simulation)"
          r"|(?:inside|living in|trapped in) (?:a |the )?(?:computer )?simulation",
          ("virtual reality", "simulated reality", "simulation hypothesis", "virtual world"),
          ("Trapped in the Game",)),
    Story("There's Another You", (878, 10765, 9648, 53, 27),
          r"clones?(?! (?:wars|trooper|army))|human cloning|cloned (?:human|version|copy)|doppelg[aä]ngers?"
          r"|identical (?:copy|duplicate) of (?:himself|herself)|(?:his|her|their) exact double",
          ("human cloning", "doppelgänger", "human clone")),
    Story("An Experiment Gone Wrong", (878, 27, 53, 10765, 28),
          r"(?:experiment|test|research|operation) (?:that |which )?(?:goes|went|has gone|gone) (?:terribly |horribly |badly )?wrong"
          r"|(?:failed|botched|disastrous) (?:science |scientific |genetic |military )?experiment|(?:lab|laboratory) accident"
          r"|(?:accidentally|unwittingly) (?:release\w*|create\w*) (?:a |an |the )?(?:\w+ ){0,2}(?:virus|monster|creature|parasite)",
          ("failed experiment", "laboratory accident")),
    Story("When Science Rewrites Nature", (878, 10765, 27, 28),
          r"genetic(?:ally)? (?:engineer\w*|modifi\w*|alter\w*|manipulat\w*|enhance\w*|experiment\w*|mutation)"
          r"|bioengineer\w*|human cloning|mutant (?:creatures?|animals?|species)|(?:altered|mutated) dna",
          ("genetic engineering", "genetic modification", "biopunk", "cloning", "human cloning"),
          ("There's Another You", "An Experiment Gone Wrong")),
    Story("The Future Belongs to Machines", (878, 10765, 28, 16),
          r"(?:war|battle|fight) (?:between|against|with) (?:humans and )?(?:the )?(?:robots|machines|artificial intelligence)"
          r"|(?:machines|robots|artificial intelligence) (?:rebel|take over|rule|have taken control)|robot uprising",
          ("ai takeover", "robot uprising", "machine rebellion"), ("Robots, Cyborgs and Artificial Minds",)),
    Story("In the Path of Disaster", (28, 878, 12, 18, 53, 10759),
          r"(?:massive|devastating|catastrophic|powerful|deadly) (?:earthquake|tsunami|hurricane|tornado|flood|storm|volcanic eruption)"
          r"|(?:asteroid|comet|meteorite) (?:is )?(?:headed|heading|on a collision course) (?:for|toward|towards|with) earth|natural disasters?",
          ("natural disaster", "disaster film", "disaster television series", "earthquake", "tsunami", "volcanic eruption")),
    Story("The Battle Beyond Earth", (878, 10765, 16, 10759),
          r"interstellar (?:war|conflict|battle)|galactic (?:war|empire|civil war|republic)|space (?:fleet|battleship|battle|warfare)"
          r"|war (?:between|against) (?:the )?(?:humans and )?(?:aliens|alien race|alien species)",
          ("military science fiction", "space warfare"), ("A Long Way From Earth", "Space Opera", "Military Science Fiction")),
    Story("Earth Under Attack", (878, 28, 10765, 10759, 27),
          r"alien (?:invasion|attack|invaders?)|(?:attack|invasion) (?:on|of) earth|(?:aliens|extraterrestrials) (?:who |have )?(?:attack|invade) earth",
          ("alien invasion", "alien invasion film"), ("We're Not Alone in the Universe", "Alien Invasions")),

    # Love, friendship, family and comedy.
    Story("Love After the First Goodbye", (10749, 18, 35),
          r"second chance at love|former (?:lovers|sweethearts|couple)|ex[- ](?:lovers|boyfriend|girlfriend|husband|wife)"
          r"|reconnects? with (?:an |a |his |her )?(?:old |former )?(?:flame|lover|sweetheart)"
          r"|(?:divorced|widowed) (?:woman|man|father|mother|couple)|divorc(?:ee|ée)|(?:years|decades) (?:later|apart)[^.!?]{0,40}reunite",
          ("second chance romance", "divorce", "widow", "widower"), exclude=(27, 80, 53), romance=True),
    Story("Three's a Crowd", (10749, 18, 35, 16),
          r"love triangle|(?:caught|torn|choos\w*) between (?:two (?:men|women|lovers|suitors|brothers|sisters)|her lover|his lover)"
          r"|both (?:fall|are) in love with (?:the same|a)|rivals? in love",
          ("love triangle", "love polygon"), ("Catching Feelings",), (27, 80, 53), romance=True),
    Story("Love With Strings Attached", (10749, 18, 35),
          r"(?:arranged|contract|fake|sham|forced) marriage|marriage of convenience|(?:pretend|agree)\w* to (?:be (?:a couple|engaged|married)|marry)"
          r"|(?:engaged|betrothed|married) to (?:someone else|another)|affair with|extramarital affair|forbidden love",
          ("arranged marriage", "marital infidelity", "adultery", "forbidden love", "marriage of convenience"),
          ("For Better or Worse", "Will They Make It to the Altar?"), (27, 80, 53), romance=True),
    Story("Love in a Time of War", (10749, 18, 10752, 10768),
          r"world war (?:i|ii|one|two)|(?:first|second) world war|(?:civil|korean|vietnam) war|wartime|nazi occupation|japanese occupation",
          ("war film", "world war ii", "world war i", "korean war", "american civil war"),
          ("Life in the Shadow of World War II",), (27, 80), romance=True),
    Story("It's Complicated With the Ex", (35, 18),
          r"ex[- ](?:boyfriend|girlfriend|husband|wife|fianc[ée]e?|lover)|(?:divorced|separated) (?:parents|couple)"
          r"|(?:recently|newly) divorced|former (?:lovers|sweethearts|couple)|(?:after|following) (?:a |the |his |her )?(?:messy |bitter )?(?:breakup|divorce)",
          ("divorce", "divorced couple"), ("A Second Chance at Love", "For Better or Worse"), (27, 80, 53)),
    Story("Raising Kids on Your Own", (18, 35, 10751, 10749),
          r"(?:single|widowed|divorced|unmarried|lone) (?:mother|father|parent|mom|dad|mum)s?|(?:raises?|raising) (?:his|her) (?:\w+ )?(?:son|daughter|children) alone",
          ("single parent", "single mother", "single father", "single parenting"), exclude=(27, 53, 80)),
    Story("Like Father, Like Son", (18, 35, 10751, 12),
          r"father and (?:his |the )?(?:\w+ )?son|father[-–]son|relationship with his father"
          r"|(?:and|with) his (?:estranged|aging|elderly|widowed|biological|adoptive|absent) father|(?:and|with) his (?:teenage|young|estranged|adult|only) son",
          ("father–son relationship", "father-son relationship"), exclude=(27, 53, 80)),
    Story("Mothers and Daughters", (18, 35, 10751, 10749),
          r"mother and (?:her |the )?(?:\w+ )?daughter|mother[-–]daughter|relationship with her mother"
          r"|(?:and|with) her (?:estranged|aging|elderly|widowed|biological|adoptive|absent) mother|(?:and|with) her (?:teenage|young|estranged|adult|only) daughter",
          ("mother–daughter relationship", "mother-daughter relationship"), exclude=(27, 53, 80)),
    Story("It's a Family Affair", (35, 10751, 18, 10749, 16),
          r"family (?:reunion|gathering|business|vacation|holiday|trip|dinner|members|home|farm|secrets?)|(?:live|lives|living|stays?) with (?:his|her|their) (?:parents|family)"
          r"|(?:large|extended|wealthy|poor|working[- ]class|middle[- ]class|blended|close[- ]knit) family|(?:follows|centers on|about) (?:the lives of )?(?:a |the )?(?:\w+ ){0,2}family",
          ("family", "family relations", "parent–child relationship", "family business", "family reunion"),
          ("You Can't Pick Your Family", "Brothers and Sisters", "Mothers and Daughters", "Like Father, Like Son"),
          (27, 53, 80, 10752, 10768)),
    Story("Back Where It All Began", (18, 35, 10749, 9648, 14),
          r"(?:return\w*|go\w* back|come\w* back|moves? back) to (?:his |her |their |the )?(?:\w+ )?(?:hometown|home town|childhood home|family home|home village|native village)"
          r"|(?:returns?|comes?|goes?) home (?:after|following|for)|back to (?:the |his |her )?(?:place|town|village) (?:where )?(?:he|she|they) grew up",
          ("homecoming", "return to one's hometown")),
    Story("All in One Night", (35, 18, 80, 53, 10749, 27),
          r"(?:over|during|in|throughout) (?:the course of )?(?:one|a single) (?:\w+ )?night|(?:takes place|set|unfolds) (?:entirely )?(?:in|on|over) (?:a |one )?(?:single )?night",
          ("one-night film", "one night")),
    Story("Road Trips and Wrong Turns", (35, 18, 12, 10751, 10749),
          r"road trip|road movie|cross[- ]country (?:journey|drive|trip)|(?:drives?|travels?) across (?:the united states|america|the country)",
          ("road movie", "road film", "road trip"), exclude=(27, 53, 80)),
    Story("Friends for the Long Haul", (18, 35, 16, 10749, 10751),
          r"childhood (?:best )?friends?|(?:lifelong|longtime|long[- ]time|oldest) (?:best )?friends?|friends since childhood"
          r"|friends (?:for|of) (?:\w+ )?(?:years|decades)|(?:former|old) friends (?:who |are )?reunite",
          ("childhood friend", "lifelong friendship"), ("With Friends Like These",), (27, 53, 80)),
    Story("Someone They're Not", (35, 10749, 16),
          r"mistaken (?:identity|for (?:a|an|the))|(?:pretends?|pretending) to be (?:his|her|a|an|the)|(?:poses?|posing) as (?:a|an|the)"
          r"|secret (?:identity|double life)|(?:leads?|lives?) a double life|disguises? (?:himself|herself) as|impersonates? (?:a|an|the)",
          ("mistaken identity", "impersonation", "double life", "secret identity"), exclude=(27, 53, 80)),
    Story("Trying to Make Ends Meet", (35, 18, 10749),
          r"struggl\w* to (?:make ends meet|pay (?:the |his |her )?(?:rent|bills)|find (?:a job|work))|(?:loses|lost|quits) (?:his|her) job"
          r"|(?:unemployed|jobless|out[- ]of[- ]work) (?:\w+ )?(?:man|woman|father|mother|actor|writer|teacher|graduate)|financial difficulties|deep in debt",
          ("unemployment", "financial difficulties", "poverty"), exclude=(27, 53, 80)),
    Story("Screams and Punchlines", (35, 27),
          r"horror comedy|comedy horror|parody of (?:a |the )?(?:\w+ )?horror|zombies?|vampires?|werewolves|haunted house|monsters?",
          ("comedy horror", "comedy horror film", "horror comedy", "horror comedy film"),
          ("The Funny Side of the Afterlife", "Comedy With a Dark Side", "Horror Comedies"), require=(35, 27)),
    Story("Strictly Business, Until It Isn't", (35, 18, 10749),
          r"co[- ]workers?|office (?:workers?|romance)|(?:her|his) (?:new )?(?:boss|secretary|colleague|assistant|employer)"
          r"|company (?:president|ceo)|(?:young|wealthy|handsome|rich|arrogant) (?:ceo|businessman|executive)|workplace romance",
          ("office romance", "workplace romance"), ("Another Day at the Office",), (27, 53, 80), romance=True),

    # Broader collections for thin catalogs. Each branch still proves the
    # promise. Reserve the component subjects across movies and series.
    Story("Cowboys, Outlaws and the Old West", (37,),
          r"ranch(?:ers?|es|ing)?|cowboys?|(?:american|wild|old) west|frontier|outlaws?|bandits?|gunfighters?"
          r"|gunslingers?|gunfight|homesteaders?|cattle drive|(?:texas|u\.s\.) (?:ranger|marshal)s?|bounty hunters?",
          ("spaghetti western", "revisionist western", "cowboy", "rancher", "american frontier"),
          ("Life on the Range", "Lawmen, Outlaws and Hired Guns", "Spaghetti Westerns")),
    Story("Artists in Their Own Worlds", (99,),
          r"concerts?|world tour|band on and off stage|the (?:band|artist|musician|singer|photographer|director|writer) [\w'-]+"
          r"|(?:film|movie) (?:director|producer|crew)|(?:cast and crew|autobiography|k-pop|group of young actors)"
          r"|films of (?!the |a |an )[\w'-]+ [\w'-]+",
          ("music documentary film", "rockumentary", "concert film", "film industry", "filmmaking", "artist", "photography"),
          ("On Tour and On Stage", "A Life in Music", "The People Behind the Camera")),
    Story("Politics, Power and Paranoia", (18, 10768, 36, 53),
          r"(?:presidential|parliamentary) (?:election|campaign)|political (?:intrigue|scandal|corruption|conspiracy|ambition)"
          r"|(?:government|military) (?:cover[- ]up|conspiracy|coup)|secret (?:government|service) (?:operation|agency|agent)",
          ("political drama", "political thriller film", "political corruption", "political television series"),
          ("The Price of Power", "Inside the White House", "Political Intrigue and Power Struggles", "Political Thrillers")),
    Story("A Life Inside the Game", (16, 10765, 878, 10759),
          r"online (?:games?|role[- ]playing games?|video games?)|mmorpg|(?:virtual reality|video) games?|virtual world"
          r"|(?:professional|avid|competitive|online) gamers?|(?:trapped|transported) (?:in|into) a game",
          ("video game", "virtual reality game", "massively multiplayer online role-playing game", "virtual world"),
          ("Which World Is Real?", "Trapped in the Game")),
    Story("Dark Magic and Old Curses", (14, 10765, 27, 16, 12),
          r"(?:dark|black|forbidden) magic|evil (?:witch|sorcerer|wizard|curse)|(?:ancient|terrible|powerful|mysterious) curse"
          r"|cursed (?:by|to|with)|witchcraft|necromanc(?:y|er)|(?:evil|demonic) (?:spirit|entity)",
          ("witchcraft", "curse", "black magic", "evil spirit", "necromancy"),
          ("A Spell That Needs Breaking", "When the Supernatural Moves In", "Evil Has a Hold on Them")),
    Story("On a Mission to Bring Them Back", (28, 12, 10759, 10765, 878, 14, 10751),
          r"rescue (?:mission|operation|team)|(?:sent|assigned|hired|tasked|asked|tries|must|sets? out|attempts?) (?:to |with )?rescu(?:e|ing)"
          r"|(?:rescue|save|find) (?:his|their|her) (?:kidnapped|missing|abducted|captured|lost) (?:\w+ )?(?:family|daughter|wife|son|sister|brother|friend|father|mother|parents)",
          ("rescue mission", "hostage rescue"), ("Where Did They Go?", "Taken Hostage")),
    Story("Creatures of the Night", (27, 10765, 14, 16),
          r"vampires?|werewolves|werewolf|demons?|evil spirits?|succubus|y[oō]kai|undead|bloodsucker",
          ("vampire", "vampire film", "vampire anime and manga", "werewolf film", "demon", "yōkai", "werewolf"),
          ("When the Supernatural Moves In", "Thirst for Blood", "Vampires", "Evil Has a Hold on Them")),

    # Lives and events on the record. The genre alone says nothing about who
    # or what is depicted, and a historical backdrop need not be a true story.
    Story("A Life Worth Filming", (18, 36, 10402, 99, 10752),
          r"(?:biographical (?:film|drama|series)|biopic) (?:about|depicting|chronicling|based on)"
          r"|(?:based on|recounts|dramatizes|chronicles|portrays) the (?:true |early )?life of (?:the )?(?:real-life|singer|musician|author|writer|artist|actor|historical|civil rights)",
          ("biographical film", "biographical drama film", "biographical television series", "biographical documentary"),
          ("Biographical Dramas", "History Through Real Lives", "Documentary Portraits")),
    Story("Life in a Band", (10402, 99, 18, 35),
          r"(?:rock|punk|pop|metal|jazz|blues|indie|touring) band|bandmates|boy band|girl group"
          r"|(?:start|starts|form|forms|join|joins|formed) (?:a|an|the|their own) (?:new )?(?:band|musical group)"
          r"|band(?:'s)? (?:first|last|final|world|reunion) (?:tour|concert|gig)",
          ("boy band", "rock band", "girl group"), ("On Tour and On Stage", "A Life in Music")),
    Story("The Show Must Go On", (10402, 18, 35, 10749),
          r"broadway (?:show|musical|production|play)|theat(?:er|re) (?:company|troupe|production)"
          r"|(?:stage|stages|staging|rehearse|rehearsing|put on) (?:a|the|their|an) (?:new |school )?(?:play|musical|show)"
          r"|ballet (?:dancer|company|school)|ballerina|opera singer|musical theatre",
          ("backstage musical", "ballet", "musical theatre", "theatrical troupe")),
    Story("The People Who Make the Movies", (18, 35, 99, 10402),
          r"(?:follows|centers on|about) (?:an? |the )?(?:\w+ ){0,2}(?:filmmaker|screenwriter|cinematographer)"
          r"|(?:actor|actress) (?:gets|lands|wins|auditions for) (?:a|the) (?:lead |leading )?role in (?:a|an|the) (?:\w+ )?(?:film|movie)"
          r"|(?:actor|actress|director|stuntman|cameraman) (?:\w+ ){0,2}on (?:a film |a movie |the film )?set|"
          r"(?:aspiring|struggling|young|retired|famous|aging|washed-up|silent|hollywood) (?:film |movie )?(?:actor|actress|filmmaker|screenwriter)"
          r"|(?:film|movie) (?:director|star|producer|crew)|shooting (?:a|his|her|their) (?:new |first )?(?:film|movie)"
          r"|hollywood (?:studio|star|screenwriter)|(?:direct|directs|produce|produces) (?:her|his) first (?:film|movie)",
          ("filmmaking", "film industry", "film director", "screenwriter"),
          ("The People Behind the Camera", "Artists in Their Own Worlds")),
    Story("All Eyes on the Election", (18, 36, 35, 99, 10768, 53),
          r"(?:presidential|mayoral|senate|gubernatorial|political|election) campaigns?|(?:presidential|mayoral|parliamentary|general) elections?"
          r"|running for (?:president|office|governor|mayor)|(?:electoral|campaign) (?:politics|manager)|political candidate",
          ("election campaign", "presidential election", "election fraud"), ("Politics, Power and Paranoia",)),
    Story("Fighter Pilots and Air Battles", (10752, 10768, 36, 28, 18, 99),
          r"fighter pilots?|bomber (?:pilot|crew|squadron)|fighter squadron|combat pilots?|air combat|aerial warfare"
          r"|battle of britain",
          ("aerial warfare", "battle of britain", "fighter pilot")),
    Story("Behind Enemy Lines", (10752, 10768, 36, 18, 28, 99),
          r"behind enemy lines|(?:french|polish|danish|german|dutch|norwegian) resistance|(?:resistance|partisan) fighters?"
          r"|(?:nazi|german|japanese)[- ]occupied|(?:escape|escapes|escaping) from (?:a |the )?(?:pow|prisoner.of.war) camp",
          ("french resistance", "polish resistance movement in world war ii"),
          ("Life in the Shadow of World War II",), (878, 10765, 14)),
    Story("Battles at Sea", (10752, 10768, 36, 28, 99),
          r"submarine (?:captain|commander|crew|warfare)|(?:nuclear|military|german|american|soviet) submarine"
          r"|u-boats?|naval (?:battle|warfare|combat|blockade)|(?:navy|naval) destroyer|battleship|aircraft carrier",
          ("naval warfare", "submarine warfare"), ("Trouble on the High Seas",)),
    Story("Lives Divided by Civil War", (36, 37, 10752, 10768, 18, 99),
          r"(?:american|spanish|russian|irish|chinese|english) civil war|(?:union|confederate) (?:soldier|officer|army|cavalry)",
          ("american civil war", "spanish civil war", "russian civil war", "chinese civil war")),
    Story("Reporting From the Front", (99, 36, 10752, 10768, 18),
          r"war (?:reporter|photographer|correspondent|journalist)s?|(?:combat|conflict|battlefield) (?:reporter|photographer|journalist)s?"
          r"|journalists? (?:covering|reporting on) (?:the |a )?(?:war|conflict)",
          ("war correspondent", "war photography"), ("Chasing the Story",)),
    Story("The Road to the Revolution", (36, 10752, 10768, 18, 99),
          r"(?:french|russian|american|mexican|cuban|iranian|chinese) revolution|(?:anti-colonial|revolutionary) (?:war|movement|uprising|forces)"
          r"|revolutionaries (?:fight|attempt|plot|plan|organize)",
          ("french revolution", "mexican revolution", "russian revolution", "cuban revolution")),
    Story("Gold Fever", (37, 12, 36, 18, 28),
          r"gold (?:rush|prospectors?|mines?|mining|miners?|fields?)|(?:search|prospect|prospecting|digging) for gold|struck gold in",
          ("gold rush", "california gold rush", "klondike gold rush", "gold mining"), ("In Search of Lost Treasure",)),
    Story("The Modern West", (37,),
          r"(?:modern[- ]day|contemporary) (?:american |texas )?(?:west|western|cowboys?|ranch(?:ers?)?)",
          ("contemporary western film", "neo-western", "modern western", "contemporary western")),
    Story("A Different Kind of Western", (37,),
          r"(?:revisionist|neo|contemporary|spaghetti|space|acid|horror)[- ]western",
          ("revisionist western", "neo-western", "contemporary western film", "space western",
           "weird west", "spaghetti western", "acid western", "horror western", "manchurian western"),
          ("The Modern West", "Spaghetti Westerns", "Revisionist Westerns")),
    # Place is part of each premise. Require a setting or protagonist cue
    # in the lead. A production country or the lone name of a city is not one.
    Story("Crime in the Five Boroughs", (80, 53, 9648),
          r"(?:in|to|of) (?:the )?(?:new york city|brooklyn|manhattan) (?:neighborhood|borough|underworld)"
          r"|(?:in|of) (?:the )?(?:\d{4}s? |east |west |upper |lower )+(?:new york city|brooklyn|manhattan|the bronx|harlem)|"
          r"(?:in|of|through|to|across) (?:new york city|brooklyn|manhattan|the bronx|harlem)"
          r"|(?:new york(?: city)?|brooklyn|manhattan|nypd) (?:police|detective|cop|gangster|crime|mob|bank|lawyer|city police)"
          r"|nypd (?:officer|sergeant|lieutenant)",
          ("new york city police department",), require=(80,)),
    Story("Crime on the Streets of L.A.", (80, 53),
          r"(?:in|through|to) (?:\d{4}s? |east |south |downtown |west |north )los angeles"
          r"|(?:a|an|the) los angeles (?:slacker|thief|gangster|driver|attorney|prosecutor|lawyer)"
          r"|(?:in|of) (?:the )?los angeles (?:underworld|suburbs|neighborhood)|"
          r"(?:set in|in|of|through|to|across) (?:los angeles|south central l\.a\.)"
          r"|(?:los angeles|lapd) (?:police|detective|cop|gang|officer)|lapd (?:sergeant|lieutenant)",
          ("los angeles police department",), require=(80,)),
    Story("London Under Suspicion", (9648, 80, 53),
          r"(?:set in|lives in|working in|living in|streets of|takes place in|based in|murders in|in victorian) london"
          r"|london (?:detective|police|crime|gangster|underworld)|scotland yard (?:inspector|detective|officer)",
          ("metropolitan police service",), exclude=(27, 878, 10765)),
    Story("Falling in Love in New York", (10749, 35, 18),
          r"(?:set in|living in|lives in|moves? to|in|working in) (?:new york city|brooklyn|manhattan)"
          r"|(?:new york|manhattan)[- ]based (?:writer|journalist|lawyer|artist)", romance=True),
    Story("From the Streets of Tokyo", (16, 28, 80, 10759, 10765, 18),
          r"(?:moved? to|lives? in|living in|in) (?:the )?tokyo (?:suburbs|neighborhood|district)"
          r"|in (?:\d{4}s? |downtown |central |postwar )tokyo|(?:streets|nightclubs|neighborhoods|environments) of tokyo"
          r"|(?:a|the|an) (?:\w+ ){0,2}tokyo (?:bureaucrat|detective|student|resident|taxi driver)"
          r"|(?:moves? to|attacks? on|(?<!life )(?<!filmed )(?<!shot )in) (?:neo-)?tokyo(?! (?:bay|tower|university)|, lives in )"
          r"|tokyo (?:metropolitan police|police department|district|neighborhood|high school)"),
    Story("Life in Seoul", (18, 35, 80, 10749, 9648),
          r"(?:set in|living in|lives in|streets of|moves? to|takes place in|based in|working in|in) seoul"
          r"|seoul (?:police|district|neighborhood|high school|prosecutor)"),
    Story("For the Love of Paris", (10749, 18, 35),
          r"(?:set in|living in|lives in|streets of|moves? to|takes place in|working in|in) paris(?!,? texas)|parisian (?:artist|writer|student|woman)", romance=True),
    # Everyday lives and major turning points.
    Story("The Things We Inherit", (18, 35, 9648, 27, 10749),
          r"(?:inherits?|inherited|inheriting) (?:an? |the |her |his |their )?(?:\w+ ){0,2}(?:house|mansion|fortune|estate|castle|farm|business|company|hotel|property|wealth)"
          r"|(?:family|large|vast|unexpected|substantial) inheritance|(?:his|her|their) (?:late |deceased )?father's will", ("inheritance",)),
    Story("When a Marriage Ends", (18, 35, 10749),
          r"(?:getting|seeking|filing for|going through|finalizing) (?:a |their )?divorce|divorce (?:proceedings|lawyer|attorney|papers)"
          r"|(?:newly|recently) divorced|(?:divorced|separated) (?:couple|parents)",
          ("divorce", "divorce film"), ("For Better or Worse", "Strictly Business, Until It Isn't")),
    Story("The Affair", (18, 10749, 53, 35),
          r"(?:extramarital|extra-marital|adulterous|illicit|secret love) affairs?|(?:has|having|begins|starts|discovers) an affair with"
          r"|(?:husband|wife|spouse) (?:has been|is) cheating|(?:unfaithful to|cheating on) (?:her|his|their) (?:wife|husband|spouse)",
          ("adultery", "extramarital affair", "infidelity"), ("Three's a Crowd",)),
    Story("Leaving Home", (18, 35, 10749, 10751),
          r"(?:leaves?|leaving) (?:the |her |his |their )?(?:family |parents' )?home (?:for|to)|(?:leaving|leaves|goes|heads|heading) (?:off )?to college"
          r"|(?:first (?:day|year)|freshman year) (?:at|of|in) (?:college|university)",
          related=("Nobody Warned Me About Growing Up",)),
    Story("The Family Business", (18, 35, 80, 10749),
          r"(?:family|family-owned) (?:business|company|restaurant|hotel|empire|farm|corporation)|(?:son|daughter|heir) (?:of|to) (?:a |the )?(?:\w+ ){0,2}(?:conglomerate|tycoon|corporate empire|chaebol)"
          r"|(?:take|takes|taking) over (?:his|her|their) (?:father|mother|family)'s (?:business|company|restaurant|empire)",
          ("family business", "chaebol")),
    Story("Stories From the Classroom", (18, 35, 10751, 16),
          r"(?:school|substitute|music|math|english|history|art|homeroom|new) teachers?|(?:teaches|teaching) (?:at|in) (?:an? |the )?(?:\w+ ){0,2}school"
          r"|(?:school|academy) (?:principal|headmaster|headmistress)|teacher and (?:his|her|the) students",
          ("teacher", "schoolteacher"), ("School Days and Growing Pains",)),
    Story("Starting Over Somewhere New", (18, 35, 10749, 16, 10751),
          r"(?:moves?|moving|relocates?) (?:with (?:his|her|their) family )?to (?:a|an|the) (?:new|small|quiet|seaside|rural|coastal) (?:town|city|village|neighborhood)"
          r"|(?:transfer student|transfers? to (?:a |an )?(?:new |another )?(?:high )?school)"
          r"|(?:family|parents) (?:have |has )?(?:just )?moved to",
          related=("Back Where It All Began",)),
    Story("A Life on the Page", (18, 35, 10749, 9648, 53),
          r"(?:aspiring|struggling|successful|famous|best-selling|bestselling|reclusive|romance|crime|horror|mystery|young) (?:novelist|writer|author)"
          r"|(?:write|writing|finish|publishing) (?:a |his |her |their )?(?:first |new |next )?(?:book|novel|manuscript)|writer's block",
          ("novelist", "writer's block", "author")),
    Story("All the World's a Stage", (16, 35, 18, 10751, 10402),
          r"(?:school|local|amateur|community) (?:theat(?:er|re)|play|musical|production|talent show)|(?:drama|theat(?:er|re)|acting) club"
          r"|(?:enter|enters|entering|compete in) (?:a |the )?(?:talent|singing|dance|music) (?:show|contest|competition)",
          related=("The Show Must Go On", "After the Last School Bell")),

)


# Direct classifications belong to this particular work. Source books,
# adaptations, broad subject labels and incidental mentions cannot qualify.
STORIES += (
    Story("Here We Go Again", (878, 35, 14, 10765, 9648),
          r"time loop|reliv(?:es?|ing) (?:the |a )?same (?:day|night|hour|minute)",
          direct_genre=True, facts=("time loop", "time loop film", "time loop fiction"),
          related=("When the Timeline Breaks",)),
    Story("Someone Is Watching", (53, 80, 878, 18, 9648),
          r"under (?:constant |police |government )?surveillance|surveillance expert|wiretapp?ing",
          direct_genre=True, facts=("surveillance film",)),
    Story("Fathers and Daughters", (18, 35),
          r"father[-– ]daughter (?:relationship|bond|duo)|father and (?:his (?:estranged |teenage |young )?)?daughter",
          related=("It's a Family Affair",)),
    Story("Mothers and Sons", (18, 35),
          r"mother[-– ]son (?:relationship|bond|duo)|mother and (?:her (?:estranged |teenage |young )?)?son",
          related=("It's a Family Affair",)),
    Story("FBI Cases", (53, 80, 9648),
          r"f\.?b\.?i\.? (?:special )?agents?|(?:investigation|case) (?:by|for) the fbi",
          related=("Working the Case",)),
    Story("Clones and Their Originals", (878, 10765),
          r"(?:human|genetic) clones?|clone of (?:himself|herself|themselves|his|her|their)|human cloning",
          related=("There's Another You",)),
    Story("Caught Between Parallel Worlds", (878, 10765, 14),
          r"parallel (?:worlds?|universes?|realit(?:y|ies)|dimensions?)|multiverse",
          related=("Through the Door to Another World",)),
    Story("The World Comes Undone", (878, 10765, 28, 53), "",
          direct_genre=True, facts=("apocalyptic film", "apocalyptic fiction"),
          related=("Who Survives the End of the World?", "Life After the Apocalypse")),
    Story("Science Fiction With a Sense of Humor", (35, 878, 10765), "",
          direct_genre=True, facts=("science fiction comedy", "science fiction comedy film")),
    Story("Animated Love Stories", (16, 10749, 35), "", require=(16,),
          direct_genre=True, facts=("romantic comedy anime and manga", "romance anime and manga"),
          related=("Catching Feelings",)),
    Story("Fantasy After Dark", (14, 10765, 16), "",
          direct_genre=True, facts=("dark fantasy", "dark fantasy film", "dark fantasy anime and manga"),
          related=("Dark Magic and Old Curses",)),
    Story("Cyberpunk Futures", (878, 16, 10765), "",
          direct_genre=True, facts=("cyberpunk", "cyberpunk film", "cyberpunk anime and manga"),
          related=("A World You Wouldn't Want to Live In",)),
    Story("Where Sci-Fi Meets Horror", (27, 878), "",
          direct_genre=True, facts=("science fiction horror film", "science fiction horror"),
          related=("An Experiment Gone Wrong",)),
    Story("A Slasher Movie Night", (27,), "", direct_genre=True, facts=("slasher film",), medium="movie"),
    Story("The Mind Plays Tricks", (27,), "",
          direct_genre=True, facts=("psychological horror film", "psychological horror fiction"),
          related=("Psychological Horror",)),
    Story("The Shadows of Neo-Noir", (80, 53, 9648), "", direct_genre=True, facts=("neo-noir", "neo-noir film"),
          related=("Film Noir and Neo-Noir",)),
    Story("Only in a Sitcom", (35,), "", direct_genre=True, facts=("sitcom", "situation comedy"), medium="series"),
    Story("Romantic Comedies on TV", (35,), "", medium="series",
          direct_genre=True, facts=("romantic comedy television series", "romantic comedy"),
          related=("Catching Feelings",)),
    Story("History on a Grand Scale", (36,), "", direct_genre=True, facts=("epic film", "historical epic film")),
)


def classifications(work, record):
    from .title_evidence import verified_work
    facts = record.get("facts") or {}
    if not isinstance(facts, dict) or facts.get("source_work") or not verified_work(work, record):
        return frozenset()
    labels = facts.get("genre")
    if not isinstance(labels, (list, tuple)):
        return frozenset()
    return frozenset(label for label in labels if isinstance(label, str))


RELATED = {story.title: story.related for story in STORIES}
EDITION_RELATIONS, _EDITION_INDEX = catalog_editions.index(STORIES, COLLECTIONS)
EDITORIAL_RELATIONS = RELATED | COLLECTIONS | EDITION_RELATIONS
KEEPABLE = STORIES + catalog_editions.EDITIONS
_PATTERNS = tuple((s, re.compile(r"\b(?:" + s.cue + r")\b")) for s in STORIES if s.cue)
_ROMANCE = {"romantic comedy", "romance film", "romantic comedy film", "romance television series",
            "romantic comedy television series", "romance anime and manga", "romantic drama"}


@lru_cache(maxsize=512)
def _in_genres(genres):
    return tuple(s for s in STORIES if not genres.isdisjoint(s.genres)
                 and genres.isdisjoint(s.exclude) and genres.issuperset(s.require))


@lru_cache(maxsize=512)
def _patterns(genres):
    allowed = {s.title for s in _in_genres(genres)}
    return tuple((s.title, pattern) for s, pattern in _PATTERNS if s.title in allowed)


def extract(synopsis, genres):
    """Drop the raw text immediately. Late plot details are poor evidence for a shelf."""
    lead = (synopsis or "")[:280].casefold()
    if not lead:
        return frozenset()
    return frozenset(title for title, pattern in _patterns(frozenset(genres)) if pattern.search(lead))


def original_matches(work):
    labels = getattr(work, "classifications", frozenset())
    if not work.facts and not work.story_cues and not labels:
        return
    genres = frozenset(work.item.genre_ids)
    for story in _in_genres(genres):
        if story.romance and 10749 not in genres and work.facts.isdisjoint(_ROMANCE):
            continue
        facts = (labels if story.direct_genre else work.facts).intersection(story.facts)
        if story.medium and (not facts or work.item.key.media_type.value != story.medium):
            continue
        # Treat a catalog superhero classification as ambiguous in stories
        # about simulations or giant robots, as with the base shelf editor.
        if facts & {"superhero film", "superhero television series"} and not work.facts.isdisjoint(
                {"mecha", "cyberpunk", "simulation hypothesis"}):
            facts = set()
        if facts:
            proof = "Catalog classification · " + min(facts)
        elif story.title in work.story_cues:
            proof = "Story summary · " + story.title
        else:
            continue
        for genre in sorted(genres.intersection(story.genres)):
            yield genre, story.title, proof


def matches(work):
    if not getattr(work, "exact_story_identity", False):
        yield from original_matches(work)
        return
    originals = tuple(original_matches(work))
    yield from originals
    yield from catalog_editions.matches(work, originals, _EDITION_INDEX)
