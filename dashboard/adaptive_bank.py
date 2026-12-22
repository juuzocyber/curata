"""Authored taste choices. IDs, option order and tags are persisted semantics.

Each line is ID | prompt | left tags and text | right tags and text. A plus
joins related cues within one answer. The examples describe possible stories,
never specific titles or their eligibility. Append new IDs, don't renumber.
"""

GENRES = """
a001|Which would you put on tonight?|western A western|mystery A mystery
a002|What kind of show do you come back to?|comedy A comedy|drama A drama
a003|What sounds good on a big screen?|science Science fiction|adventure An adventure
a004|What’s more fun to watch with friends?|horror A scary movie|romance A love story
a005|Which would you stay up late for?|crime A crime story|fantasy A fantasy
a006|What would you watch on a free afternoon?|documentary A documentary|animation An animated movie
a007|You get to pick the movie. What’s it going to be?|family A movie for the whole family|thriller A thriller
a008|Which trailer would catch your eye?|action An action movie|history A story from history
a009|Which story would you put on next?|war Life during a war|music A band on tour
a010|Which movie would get your vote?|western A western|action An action movie
a011|What are you in the mood for right now?|comedy Something funny|romance Something romantic
a012|What kind of series would you start this weekend?|science A sci-fi series|crime A crime series
a013|Which would you rather do tonight?|mystery Try to solve a mystery|horror Watch something scary
a014|Which show sounds worth starting?|drama A falling out between old friends|thriller A tense race against time
a015|Which kind of movie do you make time for?|adventure An adventure movie|family A family movie
a016|What would you like to escape into for a while?|fantasy A world full of magic|history A different time in history
a017|Which story would you try first?|documentary A documentary about a small town|music A story about a young musician
a018|Which section would you browse first?|animation Animation|war War movies
a019|A friend offers you two movies. Which would you take?|western A western|adventure An adventure movie
a020|Which show sounds more like your kind of thing?|comedy A comedy about roommates|family A show everyone in the family can watch
a021|Where would you rather spend the next two hours?|science In a future shaped by new inventions|fantasy In a kingdom ruled by magic
a022|Which story would you keep watching?|mystery A stranger disappears without a trace|crime Two friends start selling stolen goods
a023|What would you rather see on a rainy day?|drama A family drama|romance A love story
a024|Which movie would you go to the theater for?|action An action movie|horror A horror movie
a025|What sounds good with the lights down?|thriller A thriller|animation An animated movie
a026|Which story sounds worth an evening?|history A drama about a past ruler|music The story of a singer’s big break
a027|What would you choose for a movie club?|war A war movie|documentary A documentary
a028|Which setting draws you in?|western A frontier town in the Old West|fantasy A village under a spell
a029|What do you want from a movie tonight?|comedy A good laugh|thriller A good dose of suspense
a030|Which story would you give a chance?|science A machine changes the way we live|history A royal family loses power
a031|Which should we watch next?|mystery A mystery|romance A romance
a032|What kind of movie do you tend to finish in one sitting?|drama A drama|action An action movie
a033|Which movie sounds like a fun night out?|adventure A race to find lost treasure|animation A new animated movie
a034|What kind of series would you make time for?|crime A series about a criminal trial|war A series set during a war
a035|Which kind of movie would you try on a whim?|horror A horror movie|music A movie about a musician
a036|Which would you rather watch this Sunday?|family A family movie|documentary A documentary
a037|What would you like to see more of?|western Westerns|drama Dramas
a038|Which one would you pick for movie night?|comedy A comedy|adventure An adventure
a039|Which would you pick for a late show?|science A sci-fi movie|horror A horror movie
a040|Which story would you want to see through?|mystery A puzzle no one can solve|thriller A tense standoff
a041|What type of movie do you usually go for?|romance Romance|crime Crime
a042|You’re picking for a group. What wins?|action An action movie|family A movie for all ages
a043|What would you put at the top of your list?|fantasy A fantasy movie|documentary A documentary
a044|Which way would you spend a quiet night in?|music Watching a story about a band|animation Watching an animated movie
a045|Which part of the past would you rather visit?|history Life at a royal court|war Life on the front line
""".strip().splitlines()

HABITS = """
a046|How do you find your next movie?|popular I see what everyone’s watching|gems I look for something people missed
a047|What brings you back after a great movie?|creator The same director|story The same idea told a different way
a048|What do you look for when you finish a show?|seed A show like the one I just finished|genre More shows in the same genre
a049|Which list would you check first?|acclaimed The highest rated movies|popular The biggest hits
a050|You’ve got one night free. What do you try?|gems A little-known movie|acclaimed A movie with great ratings
a051|What would you browse on a friend’s shelf?|creator Movies by one filmmaker|genre Movies in one genre
a052|How do you choose a movie when you’re stuck?|seed Find something like an old favorite|popular Pick something everyone knows
a053|Which recommendations would you try first?|story Stories with a theme in common|genre Movies from the same genre
a054|You loved a movie. Where do you look next?|creator The director’s other work|seed Movies like the one I loved
a055|Which would make you stop scrolling?|mid A title I’ve heard here and there|gems A movie hardly anyone knows
a056|What’s your way into a genre you rarely watch?|acclaimed Start with the highest rated movies|mid Try one I’ve heard a bit about
a057|What makes a good movie marathon?|creator Watching one director’s work|popular Watching a string of big hits
a058|What would you like help finding?|story Different takes on a favorite theme|gems Good movies that slipped past me
a059|Which list sounds more useful?|acclaimed Movies with top ratings|seed Movies like my favorites
a060|How familiar do you like your choices to be?|mid Titles I vaguely recognize|popular Titles just about everyone knows
a061|A friend offers two suggestions. What’s the bigger draw?|story A theme I’m interested in|acclaimed A great audience rating
a062|What would you like to find next?|seed A movie like one I loved|gems A good movie most people missed
a063|How would you spend a weekend exploring movies?|genre Try a bunch from one genre|gems Dig for overlooked movies
a064|What gets you to try a new show?|popular Everyone’s watching it|story The story tackles a favorite theme
a065|Which shortcut helps you choose?|creator Follow a director I like|acclaimed Go by high ratings
""".strip().splitlines()

ERAS = """
a066|Which movies would you look for tonight?|classic Movies made before 1990|modern Movies made in 2010 or later
a067|If you felt like an older movie, which years would you try?|nineties 1990 through 2009|classic Before 1990
a068|What goes on your weekend watchlist?|modern Movies from 2010 onward|nineties Movies from 1990 through 2009
""".strip().splitlines()

LANGUAGE = """
a069|Which movies do you tend to seek out?|world Movies in languages other than English|english Movies made in English
""".strip().splitlines()

STYLE = """
a070|The same story gets made twice. Which version interests you?|animation The animated version|live The live-action version
a071|What kind of western sounds good?|western+classic One made before 1990|western+modern One made in 2010 or later
a072|Which comedy would you give a try?|comedy+english A comedy made in English|comedy+world A comedy in another language
a073|Which take on the future would you try?|science+nineties Sci-fi from 1990 through 2009|science+modern Sci-fi from 2010 onward
a074|What kind of mystery would you start tonight?|mystery+world A mystery in a language other than English|mystery+english A mystery made in English
a075|Which drama would you save for later?|drama+modern A drama made in 2010 or later|drama+classic A drama made before 1990
a076|Where would you start with action movies?|action+classic Movies made before 1990|action+nineties Movies made from 1990 through 2009
a077|Which way would you watch a fantasy story?|fantasy+live With live actors|fantasy+animation In animation
a078|Which crime show would you be more likely to start?|crime+world One made in a language other than English|crime+english One made in English
a079|How far back would you go for a good scare?|horror+nineties Horror from 1990 through 2009|horror+classic Horror from before 1990
a080|What kind of love story would you try?|romance+world A romance in a language other than English|romance+english A romance made in English
a081|Which animated movie would you pick?|animation+modern One from 2010 or later|animation+nineties One from 1990 through 2009
a082|Which family movie gets your vote?|family+animation An animated one|family+live One with live actors
a083|What would you try on documentary night?|documentary+world A documentary in a language other than English|documentary+english A documentary made in English
a084|Which adventure would you like to see?|adventure+live One filmed with live actors|adventure+animation One told through animation
a085|Which thriller would you choose first?|thriller+classic A thriller from before 1990|thriller+modern A thriller made in 2010 or later
a086|What language would you pick for a historical drama?|history+english English|history+world A language other than English
a087|Which music movies would you browse first?|music+classic Movies from before 1990|music+nineties Movies from 1990 through 2009
a088|Which era of war movies interests you?|war+modern Movies made since 2010|war+classic Movies made before 1990
a089|Which space adventure would you see first?|frontier+animation An animated one|frontier+live One with live actors
""".strip().splitlines()

STORIES = """
a090|Who should the movie follow?|investigation A detective hunting a killer|theft Thieves planning a museum robbery
a091|Which first scene makes you curious?|time Someone wakes up yesterday|contact A radio host hears an alien voice
a092|Which first scene pulls you in?|collapse A virus shuts down a city|control Cameras appear in every home
a093|Which secret would you want to know?|underworld Who runs a crime family|perception Why two strangers share a memory
a094|Which journey would you take?|frontier A flight to a distant planet|journey A quest to lift an ancient curse
a095|Who would you rather get to know?|growing A teenager finding their place|obsession An artist who can’t stop working
a096|What would keep you watching?|society Neighbors stand up to a rich landlord|vendetta A friend sets out to get even
a097|Which mystery sounds stranger?|time A day keeps repeating|perception A dream starts coming true
a098|Whose plan would you like to see unfold?|theft Thieves trying to rob a casino|vendetta A rival plotting revenge
a099|Which change would you rather see play out?|contact Aliens land outside a small town|collapse The last city on Earth goes dark
a100|Which story sounds more exciting?|underworld Two gangs fight for control of a port|investigation A detective hunts a missing suspect
a101|What’s worth taking a risk for?|frontier Reaching the far side of the galaxy|control Escaping a city that tracks everyone
a102|What kind of trouble sounds interesting?|growing Starting over at a new school|society Crossing a town’s class divide
a103|Who would you rather watch for two hours?|journey A warrior searching for a lost kingdom|obsession A painter obsessed with a single portrait
a104|Which call would you want to hear more about?|contact A signal from an alien civilization|investigation A tip about an unsolved case
a105|Which story sounds more fun to untangle?|theft A bank job goes off the rails|time A traveler keeps changing the past
a106|Who would you rather spend a season with?|society Workers fighting for fair wages|underworld A family fighting over a crime empire
a107|Where would you like the story to go?|frontier A distant moon|collapse Earth after the end of civilization
a108|Which character keeps you guessing?|obsession A writer obsessed with a stranger|perception A witness who can’t trust their memory
a109|Which fight would you like to see?|control Neighbors rebel against a dictatorship|vendetta A prisoner returns for revenge
a110|Whose first big trip sounds more interesting?|growing A teenager leaving home for the first time|journey A hero setting out on a legendary quest
a111|Which discovery would you watch a movie about?|perception A woman finds a photo from her dreams|contact A farmer finds an alien visitor
a112|Who’s in more interesting trouble?|underworld A driver who owes the mob money|theft A thief locked inside a vault
a113|Which mission gets your attention?|investigation Solving a string of murders|vendetta Avenging an old betrayal
a114|What would you rather explore?|time Two versions of the same day|frontier A newly discovered planet
a115|Which community would you like to learn about?|society A town divided by wealth|control A town run by a single company
a116|Which challenge sounds worth watching?|journey Retrieving a sword from a legend|collapse Finding shelter after civilization falls
a117|Whose secret would you want to hear?|growing A teenager trying to fit in|perception A stranger with someone else’s memories
a118|Who would you spend two hours following?|obsession A chess player obsessed with winning|investigation A detective reopening an old case
a119|Which future makes you want to know more?|contact Humans live alongside aliens|control A computer decides where everyone lives
a120|What’s the more interesting reason to go home?|vendetta Settling an old score|growing Figuring out where you belong
a121|Which opening would make you stay?|collapse The last survivors of an outbreak meet|time A clock sends a town back ten years
a122|Which secret world would you visit?|frontier A hidden base on Mars|underworld The back rooms of a crime syndicate
a123|Which story would you tell a friend about?|theft A crew tries to steal a diamond|journey A hero tries to return a magic ring
a124|What sounds more unsettling?|obsession An obsessed stranger following you|control The government watching your every move
a125|What kind of conflict would you watch?|society Tenants take on a wealthy developer|investigation A detective tries to prove a suspect lied
a126|What would you like to see someone discover?|perception Their whole life might be a dream|frontier A new home beyond our solar system
a127|Which story deserves another episode?|underworld A mob boss tries to hold on to power|vendetta A betrayed friend plans to get even
a128|Which turning point would you watch?|growing Two friends face life after graduation|time Two friends get to relive one day
a129|Which arrival makes a better opening scene?|journey A hero returns from a legendary quest|contact A visitor lands from another planet
a130|Which danger would keep you watching?|collapse A city falls apart during an outbreak|theft A robbery goes wrong
a131|Whose secret would you rather uncover?|control A company reading everyone’s messages|investigation A detective hiding evidence in a case
a132|Which dilemma sounds more interesting?|obsession Giving up a lifelong obsession|society Challenging prejudice at work
a133|What makes a better twist?|perception A memory turns out to be fake|vendetta A favor turns out to be revenge
a134|What would you rather watch a crew pull off?|frontier A landing on an unexplored moon|theft An art theft in broad daylight
a135|Which story sounds like a good series?|underworld A neighborhood run by rival gangs|collapse A neighborhood trying to survive a plague
a136|What’s the more interesting first day?|contact Earth hears from another civilization|growing A shy kid starts high school
a137|Which hidden truth sounds more intriguing?|control The city has been watching everyone|time The city has lived this week before
a138|Who would you rather see win?|journey A traveler facing a mythical beast|vendetta An exile out for revenge
a139|What kind of clues would you follow?|perception Pieces of a stranger’s dream|investigation Leads in a missing person case
a140|Whose double life sounds more interesting?|obsession A fan fixated on a famous singer|underworld A teacher working for the mob
a141|Which story about money interests you?|society Two families on opposite sides of a class divide|theft A crew planning a train robbery
a142|Which trip would you rather watch?|growing A teenager’s first summer away from home|frontier An astronaut’s first trip to space
a143|Which visitor would you follow?|contact An alien trying to blend in|underworld A mob boss on the run
a144|Which town would you spend a season in?|collapse One left empty by an outbreak|investigation One hiding a killer
a145|What sort of rebellion interests you?|control A city fights a surveillance system|underworld A gang turns on its boss
a146|Which discovery sounds like the start of a good story?|journey A map to a lost kingdom|perception A door into someone’s dreams
a147|What would you watch come apart?|obsession A dancer obsessed with perfection|theft A plan to rob a luxury hotel
a148|What would you root for someone to overcome?|society A community’s deep prejudices|collapse The aftermath of a global disaster
a149|Who would you follow into trouble?|frontier An astronaut stranded in orbit|vendetta An old rival out for revenge
""".strip().splitlines()

MIX = """
a150|Which western would you try?|western+comedy A western comedy|western+science A western set in space
a151|Which cowboy would you follow?|western+vendetta A rider out for revenge|western+romance A rancher falling in love
a152|Which frontier town sounds more interesting?|western+horror A ghost town that’s actually haunted|western+mystery A town where the sheriff vanishes
a153|Which western sounds like a better night out?|western+action A showdown between rival gunslingers|western+theft A gang planning a train robbery
a154|Which take on the Old West would you try?|western+history A story about a real frontier town|western+fantasy A tale about a cowboy under a spell
a155|What kind of comedy do you like?|comedy+romance A romantic comedy|comedy+action An action comedy
a156|Which would make a funnier show?|comedy+crime Crooks who are terrible at crime|comedy+science A spaceship crew that keeps getting lost
a157|Which comedy would you watch with friends?|comedy+horror A horror comedy|comedy+family A comedy for the whole family
a158|Which comedy sounds funnier?|comedy+society A comedy about the habits of the rich|comedy+fantasy A comedy set in a magic kingdom
a159|What’s a good setup for a comedy?|comedy+time Reliving the same disastrous date|comedy+growing Surviving the first week of high school
a160|Which sci-fi movie sounds better?|science+thriller A tense race to stop a rogue machine|science+adventure A trip through a new galaxy
a161|What part of sci-fi pulls you in?|science+contact Meeting aliens for the first time|science+time Trying to change the past
a162|Where would you like your sci-fi to go?|science+frontier Deep into space|science+collapse Back to Earth after a global disaster
a163|Which future would keep you up at night?|science+control A computer runs everyone’s life|science+perception No one knows if the world is real
a164|Which sci-fi show would you queue up?|science+mystery A spaceship disappears without a trace|science+horror Something hunts a crew in deep space
a165|Which kind of mystery hooks you?|mystery+investigation A detective tracks a missing witness|mystery+perception A witness remembers two different nights
a166|Where should the clues lead?|mystery+underworld To a powerful crime family|mystery+history To a secret from a royal court
a167|Which mystery would keep you guessing?|mystery+fantasy A spell makes a village disappear|mystery+time A suspect is seen in two different decades
a168|Which mystery series would you try?|mystery+comedy Two unlikely neighbors play detective|mystery+drama A family tries to explain a disappearance
a169|Who’s at the center of a good mystery?|mystery+romance Two lovers hiding a secret|mystery+obsession Someone obsessed with an old photograph
a170|What kind of drama do you like?|drama+romance A love story|drama+crime A criminal trial
a171|Whose life makes a better drama?|drama+music A singer about to lose their voice|drama+history A ruler about to lose the throne
a172|Which drama would you follow for a season?|drama+society A neighborhood divided by class|drama+growing A group of friends growing up
a173|What kind of conflict draws you into a drama?|drama+war A family split by war|drama+underworld A family split by ties to the mob
a174|What sounds like a good character drama?|drama+obsession A chef’s obsession with perfection|drama+vendetta A daughter’s search for revenge
a175|Where would you go for an adventure?|adventure+fantasy Across a magical kingdom|adventure+frontier Across the galaxy
a176|Which adventure movie sounds more fun?|adventure+action A rescue with high-speed chases|adventure+comedy A treasure hunt full of mishaps
a177|Which expedition would you join?|adventure+history A voyage with early explorers|adventure+journey A quest to find a legendary city
a178|Who would you follow on a big adventure?|adventure+family A family looking for buried treasure|adventure+romance Two explorers falling in love
a179|Which trip sounds more exciting?|adventure+time A trip through time|adventure+collapse A trek across a ruined world
a180|Which horror movie gets your vote?|horror+obsession A stranger becomes obsessed with a family|horror+collapse A town faces a zombie outbreak
a181|What would you rather be scared by?|horror+contact An alien visitor|horror+fantasy A witch’s curse
a182|Where do you like your scares?|horror+frontier On a deserted space station|horror+history In a castle during a royal siege
a183|Which nightmare would you watch?|horror+time A haunted night that never ends|horror+perception A dream that follows you home
a184|What makes a scary movie even better?|horror+mystery A mystery to solve|horror+action A fight for survival
a185|What kind of love story would you pick?|romance+fantasy Two lovers separated by a spell|romance+history A secret romance at court
a186|Which romance would you watch on a date?|romance+time A couple who meet across time|romance+music Two musicians falling in love
a187|What stands between two people in love?|romance+war A war keeps them apart|romance+society Their families come from different classes
a188|Who would you watch fall in love?|romance+growing Two teenagers on their first date|romance+science Two strangers on a distant planet
a189|What sort of trouble makes a good romance?|romance+crime A couple breaks the law together|romance+thriller A couple on the run for their lives
a190|What’s your kind of crime movie?|crime+theft A carefully planned heist|crime+investigation A detective chasing a suspect
a191|Who would you follow into the criminal world?|crime+underworld An heir to a crime family|crime+vendetta A stranger settling a score
a192|What makes a crime story interesting?|crime+society How the rich get away with a crime|crime+action The chase after the crime
a193|What kind of crime series would you follow?|crime+documentary A documentary about a real case|crime+thriller A thriller about a witness in danger
a194|Which crime would you watch a movie about?|crime+history A plot to steal a royal crown|crime+science A plot to steal people’s memories
a195|Which fantasy world sounds more inviting?|fantasy+journey A kingdom from an ancient legend|fantasy+growing A school for young magicians
a196|Which fantasy series would you start?|fantasy+war Two kingdoms at war|fantasy+control A ruler keeps everyone under a spell
a197|What kind of magic gets your attention?|fantasy+time A spell that turns back time|fantasy+perception A door into other people’s dreams
a198|Who would you follow into a magical world?|fantasy+family A family who find a secret door|fantasy+theft Thieves who steal enchanted objects
a199|What would you like to see in a fantasy movie?|fantasy+action A duel between rival wizards|fantasy+music Songs that bring things to life
a200|What makes a thriller hard to turn off?|thriller+investigation A detective racing to find a killer|thriller+theft A robbery on the verge of disaster
a201|What kind of danger keeps you on edge?|thriller+control Someone is watching every move|thriller+underworld A mob boss is hunting a witness
a202|Which thriller sounds more unsettling?|thriller+obsession A stranger fixates on a neighbor|thriller+perception A witness doubts their own memories
a203|What keeps you watching a thriller?|thriller+action Close calls and car chases|thriller+mystery A secret I want to figure out
a204|Which thriller would you stay up to finish?|thriller+vendetta An old enemy returns for revenge|thriller+time A warning comes from the future
a205|What do you enjoy in animated movies?|animation+comedy Jokes and sight gags|animation+fantasy Magical worlds
a206|What kind of animated series sounds good?|animation+science Sci-fi in the distant future|animation+action Fights and chases
a207|Which animated story would you watch?|animation+growing A teenager makes a new best friend|animation+romance Two strangers fall in love
a208|Which animated movie would you put on?|animation+music A movie about a touring band|animation+mystery A movie about a missing heirloom
a209|Which animated series do you want to try?|animation+drama A family drama|animation+horror A collection of ghost stories
a210|Which documentary would you watch all the way through?|documentary+music A band making its first album|documentary+history A turning point in history
a211|Who should a documentary spend time with?|documentary+investigation Detectives on a real case|documentary+society Workers fighting for equal pay
a212|What would you like to learn about?|documentary+war Life on the front line|documentary+frontier Life on a space station
a213|Whose life makes a better documentary?|documentary+growing Teenagers in their last year of school|documentary+obsession A collector obsessed with one rare find
a214|What’s a good subject for a documentary?|documentary+control Government surveillance|documentary+underworld The inner workings of the mob
a215|Which movie would you watch with the whole family?|family+music A story about a school band|family+mystery A mystery everyone can solve
a216|Which family story sounds more fun?|family+time A family travels back in time|family+contact A family meets an alien
a217|What would you like in a family movie?|family+growing A story about growing up|family+journey A quest from an old legend
a218|Which family adventure would you pick?|family+frontier A trip to the moon|family+western A cattle drive in the Old West
a219|Which show could everyone enjoy together?|family+history Kids exploring a famous event|family+science Kids building a robot
a220|What kind of action movie would you try?|action+science A battle with futuristic weapons|action+war A wartime rescue
a221|Who do you root for in an action movie?|action+vendetta A fighter out for revenge|action+investigation A detective chasing a killer
a222|Which action scene would you like to see?|action+theft A getaway after a daring heist|action+frontier An escape from a damaged spaceship
a223|Which action series sounds more exciting?|action+control Rebels fighting a dictatorship|action+underworld Rival gangs battling for territory
a224|Which threat makes a better action movie?|action+collapse A city overrun by zombies|action+contact An alien invasion
a225|Which chapter of history would you watch?|history+war A battle that changed a war|history+society A struggle for equal rights
a226|Whose story would you follow into the past?|history+investigation A detective solving an old royal scandal|history+vendetta A ruler avenging a betrayal
a227|What interests you in a story from history?|history+control Life under a dictator|history+underworld The rise of a crime family
a228|Which historical movie would you try first?|history+comedy A comedy set in a royal court|history+thriller A tense plot to overthrow a ruler
a229|Whose story would you like to see on screen?|history+growing A child growing up during a revolution|history+journey An explorer whose voyage became a legend
a230|What kind of wartime story would you watch?|war+action A rescue behind enemy lines|war+thriller A spy on the verge of being caught
a231|Who would you follow during a war?|war+growing A teenager coming of age|war+investigation An officer investigating a crime
a232|Which war story would you pick?|war+frontier A battle between distant planets|war+history A battle drawn from history
a233|What would you like to see after a war?|war+vendetta A soldier out for revenge|war+collapse Survivors rebuilding a ruined world
a234|What sort of war movie interests you?|war+comedy A comedy about army life|war+adventure A dangerous expedition across enemy lines
a235|Who would you follow in a movie about music?|music+growing A teenager starting a band|music+obsession A pianist obsessed with one piece
a236|Which band would you rather watch on tour?|music+comedy A band that can’t get along|music+adventure A band on a wild road trip
a237|Which music story sounds more interesting?|music+society Singers challenging prejudice|music+crime Musicians caught up in a crime
a238|What kind of trouble should a musician get into?|music+time Playing the same concert over and over|music+theft Planning to steal a rare instrument
a239|Which music movie would you try?|music+western A singing cowboy on the range|music+science A band touring the galaxy
""".strip().splitlines()

CROSS = """
a240|Which train ride would you rather watch?|western+mystery A sheriff hunts for a missing passenger|comedy+romance Two strangers keep swapping seats
a241|What’s a good reason to head west?|western+comedy Two cowboys can’t ride a horse|western+adventure A map points to buried gold
a242|Which outlaw would you follow?|western+science A bounty hunter in a space western|crime+theft A getaway driver in a bank robbery
a243|Where would you like to see a showdown?|western+action Outside a saloon at noon|science+action On a spaceship about to explode
a244|What gets you to try a cowboy movie?|western+thriller A tense standoff at a ranch|western+drama A family fight over the ranch
a245|Which unlikely pair would you follow?|comedy+investigation Two detectives who bicker constantly|adventure+fantasy Two rivals hunting a dragon
a246|What would you watch after a long day?|comedy+family A comedy for all ages|drama+romance A romantic drama
a247|Which wedding would you watch?|comedy+music The band keeps playing the wrong songs|mystery+romance The groom vanishes before the vows
a248|What might make you laugh?|comedy+contact Aliens trying to pass as human|comedy+theft Burglars trying to rob the wrong house
a249|Which space crew would you join?|science+comedy A crew that can’t land its ship|science+drama A crew struggling to get along
a250|How would you like a future city to look?|science+animation An animated city in the clouds|science+live A futuristic city with live actors
a251|Which use of a time machine sounds more interesting?|time+romance A second chance at a first date|time+investigation A chance to witness an old crime
a252|What would you watch in outer space?|frontier+theft A crew tries to steal a spaceship|frontier+mystery A whole colony vanishes overnight
a253|What could go wrong on a space mission?|frontier+contact Aliens take over the ship|frontier+obsession The captain becomes obsessed with a signal
a254|Which time loop would you watch?|time+crime The same robbery happens every hour|time+comedy A cook keeps ruining the same dinner
a255|Which secret would you follow across a series?|mystery+society A wealthy town hides its past|science+control A city secretly tracks every resident
a256|Which kind of detective show sounds good?|investigation+history A detective in a royal court|investigation+science A detective who can replay memories
a257|What would you rather see a detective tackle?|investigation+underworld A mob boss’s disappearance|investigation+theft A string of art thefts
a258|Who sounds like better company on a case?|investigation+comedy A detective who cracks jokes|investigation+drama A detective with a troubled home life
a259|Which mystery should we try to solve?|mystery+music A singer disappears during a concert|mystery+family A family hunts for a missing heirloom
a260|What sounds more fun on a night out?|action+comedy A chase full of wrong turns|adventure+fantasy A quest across a magical world
a261|Which danger would you face from the couch?|action+adventure A rescue on a collapsing bridge|horror+mystery A house that hides a deadly secret
a262|Which mission makes a better action movie?|action+time Stop the same disaster over and over|action+western Ride into town to stop a shootout
a263|Which escape would you cheer for?|action+crime Thieves trying to outrun the police|drama+war A family fleeing a war zone
a264|Which old rivalry would you watch?|vendetta+western Two cowboys settling a score|vendetta+crime Two crooks trying to get even
a265|Which close call would you watch?|theft+comedy Thieves scramble to hide a stolen statue|crime+thriller A witness tries to get to court alive
a266|Which story about the mob sounds good?|underworld+comedy A gangster tries to retire quietly|underworld+history A crime family rises during Prohibition
a267|Which deal would you watch fall apart?|crime+drama Old friends strike an illegal deal|western+theft Outlaws try to divide stolen gold
a268|What kind of monster movie sounds good?|horror+comedy A monster that keeps making mistakes|horror+thriller A monster stalking a stranded crew
a269|Which would make the better ghost story?|horror+romance A ghost still in love|horror+vendetta A ghost out for revenge
a270|Where would you rather see a haunting?|horror+music In an abandoned concert hall|horror+western In a deserted frontier town
a271|Which villain would you watch a whole movie about?|fantasy+obsession A wizard obsessed with living forever|thriller+control A ruler who spies on everyone
a272|Which fairy tale sounds more fun?|fantasy+comedy A knight afraid of horses|fantasy+romance A prince in love with a witch
a273|Which dragon story would you try?|fantasy+growing A teenager learns to train dragons|fantasy+mystery A dragon vanishes from a locked tower
a274|What would you rather discover on an island?|adventure+history The ruins of an ancient city|adventure+horror A monster hiding in the trees
a275|What sounds good for a weekend with family?|family+animation An animated family movie|family+adventure A treasure hunt for all ages
a276|Which trip would you take with the kids?|family+fantasy A trip through a magic mirror|family+comedy A road trip where everything goes wrong
a277|What kind of journey makes a good animated movie?|animation+frontier A mission to another planet|animation+journey A quest to find a legendary hero
a278|Which animated show would you watch another episode of?|animation+crime A team of clever thieves|animation+family A show the whole family can enjoy
a279|What would you watch with an old friend?|comedy+growing A comedy about growing up together|drama+music A drama about a band breaking up
a280|Whose first job would you like to see?|growing+comedy A teenager stuck at a chaotic summer camp|growing+drama A teenager supporting their family
a281|Which school story sounds more like your thing?|growing+music Friends start their first band|growing+mystery Friends search for a missing classmate
a282|What’s your kind of second chance?|romance+drama Old sweethearts meet again|comedy+time Someone relives a job interview
a283|Where would you watch a love story unfold?|romance+western On a ranch in the Old West|romance+frontier On a mission to Mars
a284|Which couple would you like to spend time with?|romance+comedy Two rivals who fall in love|romance+mystery Two strangers with a secret in common
a285|Which stage would you watch a singer take?|music+history A theater in a historical drama|music+comedy A talent show full of mishaps
a286|Which story about a band would you choose?|music+documentary A documentary about a real band|music+drama A drama about a fictional band
a287|Which kind of true story do you go for?|documentary+crime A documentary about a robbery|history+drama A drama based on a past event
a288|How would you revisit a famous trial?|documentary+history A documentary with original footage|history+crime A drama about the people on trial
a289|What would you like to see behind the scenes?|documentary+society A real campaign for fair pay|drama+control A fictional government spying on citizens
a290|Whose story sounds worth watching?|history+drama A royal family losing its influence|war+growing Young friends growing up during a war
a291|What makes a good wartime story?|war+romance A couple separated for years|war+mystery The disappearance of a whole unit
a292|Which side of a rebellion sounds interesting?|war+fantasy An army taking on a sorcerer|war+science A fleet taking on a robot empire
a293|Which journey home would you watch?|war+adventure Soldiers crossing a mountain range|science+frontier Astronauts finding a way back to Earth
a294|Which side of a city would you explore?|society+drama The divide between rich and poor|crime+underworld A neighborhood run by a gang
a295|Which near future would keep you watching?|collapse+drama A family rebuilding after an outbreak|control+thriller A whistleblower trying to evade cameras
a296|Which story would you try to untangle?|perception+mystery A witness remembers a day that never happened|thriller+crime A thief gives a false alibi
a297|What could ruin a quiet weekend?|contact+comedy Aliens crash a family picnic|horror+collapse Zombies turn up at a campsite
a298|Which discovery would you follow home?|perception+fantasy A mirror leading into a dream|time+science A machine that sends messages to yesterday
a299|Whose side of the story sounds more interesting?|vendetta+drama A family afraid of a relative’s revenge|control+science A programmer building a city that spies
a300|Which trip would you try on a slow Sunday?|journey+animation An animated quest from an old legend|frontier+documentary A documentary about exploring space
a301|Which crime story would you want to see as a comedy?|comedy+underworld A mob boss trying to go straight|comedy+investigation A detective afraid of the dark
a302|Which world sounds stranger?|control+fantasy Everyone lives under the same spell|perception+science Everyone lives inside a simulation
a303|Which story would you like to watch unfold at sea?|adventure+mystery A ship vanishes on its maiden voyage|adventure+theft Thieves plan a robbery aboard a cruise ship
a304|Which team would you follow for a whole season?|drama+investigation Detectives trying to solve a cold case|comedy+science Astronauts sharing a tiny ship
a305|Which sounds like a good late-night movie?|thriller+history A secret plot in a royal court|thriller+frontier A race to land a damaged spaceship
""".strip().splitlines()
