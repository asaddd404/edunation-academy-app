"""The demo's auto-checked homework (the lesson constructor, «Домашка»).

Every one of the nine task types appears, most of them several times, in
lessons where they make sense. Each entry is keyed by (course key, section
index, lesson index) and carries the lesson's homework settings plus its
tasks in the shape the teacher's editor saves -- they go through
app.core.homework_tasks.normalize_task in validate_content, exactly as a
teacher's save would.

Settings (relative to the moment of seeding):

* ``deadline_days``: the deadline, days from now (negative: already passed,
  so students see the answer key; 0.4: later today, so «Сегодня» lists it).
* ``opens_days``: when the homework opens (negative: already open).
* ``time_limit``: minutes per sitting, or None.
* ``attempts``: how many sittings count, or None for unlimited.
* ``per_student``: each student gets their own variant of this many tasks.

Essay answers the demo students "wrote" are in ESSAY_ANSWERS, keyed by the
essay's prompt.
"""

ALL_TYPES = ("gaps", "single", "multi", "short", "match", "tf", "order", "essay", "file")


def _opts(*items: str, correct) -> list[dict]:
    correct = {correct} if isinstance(correct, int) else set(correct)
    return [{"text": t, "correct": i in correct} for i, t in enumerate(items)]


def gaps(text: str, prompt: str = "Заполните пропуски", points: int = 2, typo: bool = True) -> dict:
    return {"type": "gaps", "prompt": prompt, "points": points, "data": {"text": text, "allow_typo": typo}}


def single(prompt: str, *options: str, correct: int = 0, points: int = 1) -> dict:
    return {"type": "single", "prompt": prompt, "points": points, "data": {"options": _opts(*options, correct=correct)}}


def multi(prompt: str, *options: str, correct: list[int], points: int = 2) -> dict:
    return {"type": "multi", "prompt": prompt, "points": points,
            "data": {"options": _opts(*options, correct=correct), "partial": True}}


def short(prompt: str, *answers: str, points: int = 1, typo: bool = False) -> dict:
    return {"type": "short", "prompt": prompt, "points": points, "data": {"answers": list(answers), "allow_typo": typo}}


def match(prompt: str, pairs: list[tuple[str, str]], points: int = 2) -> dict:
    return {"type": "match", "prompt": prompt, "points": points,
            "data": {"pairs": [{"left": a, "right": b} for a, b in pairs]}}


def tf(statement: str, correct: bool, points: int = 1) -> dict:
    return {"type": "tf", "prompt": statement, "points": points, "data": {"correct": correct}}


def order(prompt: str, *items: str, points: int = 2) -> dict:
    """Items in the correct order; the student gets them shuffled."""
    return {"type": "order", "prompt": prompt, "points": points, "data": {"items": [{"text": t} for t in items]}}


def essay(prompt: str, min_words: int, criteria: list[tuple[str, int]]) -> dict:
    return {"type": "essay", "prompt": prompt, "points": 1,
            "data": {"min_words": min_words, "criteria": [{"text": t, "points": p} for t, p in criteria]}}


def file(prompt: str, points: int = 5) -> dict:
    return {"type": "file", "prompt": prompt, "points": points, "data": {}}


AUTO_HOMEWORK: dict[tuple[str, int, int], dict] = {
    # The showcase: all nine types in one homework, deadline in two days,
    # nobody's VIP attempt yet -- open it as «Демо Ученик VIP» and try it.
    ("math", 0, 0): {
        "deadline_days": 2, "time_limit": None, "attempts": 3,
        "tasks": [
            gaps("Уравнение 3x + 6 = 0 имеет корень x = [-2]. Уравнение вида ax + b = 0 при a ≠ 0 имеет ровно [один|1] корень."),
            single("Решите уравнение 5x − 15 = 0.", "x = 3", "x = −3", "x = 15", "x = 1/3", correct=0),
            multi("Какие из уравнений являются линейными?", "2x + 7 = 0", "x² − 4 = 0", "−x = 9", "1/x = 2", "0,5x − 1 = 3",
                  correct=[0, 2, 4]),
            short("Решите уравнение 4(x − 2) = 12. Запишите только число.", "5"),
            match("Сопоставьте уравнение и его корень.",
                  [("2x = 10", "5"), ("x + 7 = 3", "−4"), ("3x − 1 = 8", "3"), ("x/2 = 4", "8")]),
            tf("Уравнение 0·x = 5 не имеет корней.", True),
            order("Расставьте шаги решения уравнения 2(x + 3) = 14 по порядку.",
                  "Раскрыть скобки: 2x + 6 = 14", "Перенести 6 в правую часть: 2x = 8", "Разделить обе части на 2: x = 4",
                  "Сделать проверку: 2(4 + 3) = 14"),
            essay("Объясните своими словами, как решать линейное уравнение. Приведите свой пример с решением.", 40,
                  [("Описан алгоритм решения по шагам", 2), ("Приведён свой пример", 2), ("Решение примера верное", 1)]),
            file("Решите в тетради уравнения №1–5 со страницы урока и пришлите фото решения.", points=5),
        ],
    },
    # Variants and a timer: each student gets 4 of the 6 tasks, 20 minutes.
    ("math", 0, 1): {
        "deadline_days": -3, "time_limit": 20, "attempts": 2, "per_student": 4,
        "tasks": [
            single("Сумма корней уравнения x² − 7x + 10 = 0 равна…", "7", "−7", "10", "−10", correct=0),
            short("Найдите произведение корней уравнения x² + 3x − 18 = 0.", "-18", "−18"),
            short("Найдите дискриминант уравнения x² − 6x + 5 = 0.", "16"),
            multi("Какие числа являются корнями уравнения x² − 5x + 6 = 0?", "2", "3", "−2", "−3", "6", correct=[0, 1]),
            tf("Если дискриминант отрицательный, квадратное уравнение не имеет действительных корней.", True),
            gaps("По теореме Виета для x² + px + q = 0: x₁ + x₂ = [-p|−p], x₁ · x₂ = [q].", typo=False),
        ],
    },
    ("math", 1, 0): {
        "deadline_days": -6, "time_limit": None, "attempts": 3,
        "tasks": [
            match("Сопоставьте функцию и описание её графика.",
                  [("y = 2x + 1", "возрастает, пересекает Oy в точке 1"), ("y = −x + 3", "убывает, пересекает Oy в точке 3"),
                   ("y = 4", "прямая, параллельная оси Ox"), ("y = 3x", "проходит через начало координат")]),
            short("Чему равен угловой коэффициент k у функции y = −5x + 2?", "-5", "−5"),
            single("Точка пересечения графиков y = 2x − 1 и y = x + 2 имеет абсциссу…", "3", "1", "−1", "2", correct=0),
            file("Постройте в тетради графики y = 2x − 1 и y = −x + 2 в одной системе координат и пришлите фото.", points=4),
        ],
    },
    ("history", 1, 0): {
        "deadline_days": 0.4, "time_limit": None, "attempts": 2,
        "tasks": [
            order("Расположите события в хронологическом порядке.",
                  "Откочёвка Керея и Жанибека в Моголистан", "Образование Казахского ханства", "Правление Касым-хана",
                  "Принятие «Касым ханның қасқа жолы»"),
            match("Сопоставьте хана и событие его правления.",
                  [("Керей и Жанибек", "основание ханства"), ("Касым-хан", "расширение границ, «Қасқа жол»"),
                   ("Хақназар-хан", "присоединение Ногайской Орды"), ("Тәуке-хан", "«Жеті жарғы»")]),
            gaps("Казахское ханство образовалось в [1465] году в долине реки [Чу|Шу|Козыбасы]."),
            tf("Первой столицей Казахского ханства считается город Сыгнак.", True),
            essay("Почему откочёвка Керея и Жанибека стала началом новой государственности? Ответ 60–120 слов.", 60,
                  [("Названы причины откочёвки", 2), ("Показана связь с образованием ханства", 2),
                   ("Использованы даты и имена", 1)]),
        ],
    },
    ("history", 1, 1): {
        "deadline_days": -10, "time_limit": 25, "attempts": 1,
        "tasks": [
            single("Свод законов «Жеті жарғы» принят при…", "Тәуке-хане", "Абылай-хане", "Касым-хане", "Есим-хане", correct=0),
            tf("«Жеті жарғы» регулировал только вопросы торговли.", False),
            short("Что означает слово «жеті» в названии свода? Запишите числом.", "7", "семь"),
            essay("Какие нормы «Жеті жарғы» кажутся вам актуальными сегодня? Объясните.", 50,
                  [("Названы конкретные нормы", 2), ("Есть собственная аргументация", 2)]),
        ],
    },
    ("mathlit", 0, 0): {
        "deadline_days": -2, "time_limit": None, "attempts": None,
        "tasks": [
            short("Товар стоил 8000 тг, его цена выросла на 15%. Сколько он стоит теперь (тг)?", "9200"),
            short("Сколько процентов составляет 45 от 180?", "25", "25%"),
            single("Цену снизили на 20%, затем ещё на 10%. На сколько процентов снизилась цена всего?",
                   "28%", "30%", "32%", "25%", correct=0),
            multi("Какие записи равны 40%?", "0,4", "2/5", "4/100", "40/100", "1/4", correct=[0, 1, 3]),
            tf("Если цену повысить на 50%, а потом снизить на 50%, она вернётся к исходной.", False),
        ],
    },
    ("reading", 0, 0): {
        "deadline_days": 1, "time_limit": None, "attempts": 2,
        "tasks": [
            single("Основная мысль текста — это…", "то, что автор хочет сказать читателю", "первое предложение текста",
                   "самый длинный абзац", "заголовок текста", correct=0),
            tf("Тема и основная мысль текста — всегда одно и то же.", False),
            multi("Что помогает определить основную мысль?", "заголовок", "ключевые слова", "вывод в конце",
                  "количество абзацев", correct=[0, 1, 2]),
            essay("Прочитайте текст урока и сформулируйте его основную мысль. Объясните, по каким признакам вы её определили.", 40,
                  [("Основная мысль сформулирована верно", 3), ("Приведены признаки из текста", 2)]),
        ],
    },
    ("physics", 0, 1): {
        "deadline_days": -4, "time_limit": 30, "attempts": 2,
        "tasks": [
            match("Сопоставьте закон и его формулировку.",
                  [("Первый закон Ньютона", "тело сохраняет скорость, если силы скомпенсированы"),
                   ("Второй закон Ньютона", "F = ma"), ("Третий закон Ньютона", "силы действия и противодействия равны")]),
            short("Тело массой 2 кг движется с ускорением 3 м/с². Какая сила на него действует (Н)?", "6"),
            single("В каких единицах измеряется сила?", "Ньютон", "Джоуль", "Ватт", "Паскаль", correct=0),
            file("Решите задачу из конспекта урока (брусок на наклонной плоскости) и пришлите фото решения с рисунком сил.", points=5),
        ],
    },
    ("physics", 1, 0): {
        "deadline_days": 3, "opens_days": -1, "time_limit": None, "attempts": 3,
        "tasks": [
            short("Напряжение 12 В, сопротивление 4 Ом. Чему равна сила тока (А)?", "3"),
            gaps("Закон Ома: I = [U] / [R]. Сила тока измеряется в [амперах|А|амперы]."),
            order("Расставьте величины по возрастанию: ток в цепи при U = 12 В и разных R.",
                  "R = 12 Ом", "R = 6 Ом", "R = 3 Ом", "R = 2 Ом"),
            tf("При увеличении сопротивления при том же напряжении сила тока увеличивается.", False),
        ],
    },
}

ESSAY_ANSWERS: dict[str, list[str]] = {
    "Объясните своими словами, как решать линейное уравнение. Приведите свой пример с решением.": [
        "Чтобы решить линейное уравнение, сначала раскрываем скобки, если они есть. Потом переносим все слагаемые с x в "
        "левую часть, а числа в правую, меняя знак при переносе. Приводим подобные и делим обе части на коэффициент при x. "
        "Мой пример: 3(x − 1) = 2x + 5. Раскрываю скобки: 3x − 3 = 2x + 5. Переношу: 3x − 2x = 5 + 3, получается x = 8. "
        "Проверка: 3·(8 − 1) = 21 и 2·8 + 5 = 21, верно.",
        "Линейное уравнение решается в несколько шагов: упростить обе части, собрать x слева, числа справа и разделить на "
        "коэффициент. Например, 5x + 4 = 19. Переношу 4 вправо: 5x = 15. Делю на 5: x = 3. Проверяю подстановкой: 15 + 4 = 19.",
    ],
    "Почему откочёвка Керея и Жанибека стала началом новой государственности? Ответ 60–120 слов.": [
        "В середине XV века в Узбекском ханстве Абулхаира усилились междоусобицы, и часть родов была недовольна его "
        "политикой. Султаны Керей и Жанибек вместе со своими сторонниками откочевали в Западное Семиречье, в долину реки Чу, "
        "где их поддержал моголистанский хан Есен-Буга. Там они получили земли и защиту, к ним приходили новые роды. "
        "Поэтому откочёвка дала начало Казахскому ханству в 1465 году: у людей появились свои правители, территория и "
        "общая власть, независимая от Абулхаира.",
        "Керей и Жанибек ушли от Абулхаир-хана, потому что народ страдал от войн и поборов. На новых землях у реки Чу они "
        "собрали вокруг себя роды и стали самостоятельными ханами. Это и стало началом нового государства — Казахского ханства.",
    ],
    "Какие нормы «Жеті жарғы» кажутся вам актуальными сегодня? Объясните.": [
        "Мне кажется актуальной норма о том, что споры решает суд биев, а не сила. Сегодня тоже важно, чтобы конфликты "
        "решались по закону. Ещё важна ответственность за свои поступки и защита семьи: в «Жеті жарғы» были правила о браке "
        "и наследстве, которые защищали детей. Это перекликается с современным семейным правом.",
    ],
    "Прочитайте текст урока и сформулируйте его основную мысль. Объясните, по каким признакам вы её определили.": [
        "Основная мысль текста: чтение развивает человека и помогает ему понимать других людей. Я определила её по "
        "заголовку, по ключевым словам, которые повторяются в каждом абзаце, и по выводу в последнем предложении, где автор "
        "прямо говорит, зачем нужно читать.",
        "Главная мысль — книги учат думать. Это видно из вывода в конце и из того, что автор приводит примеры в каждом абзаце.",
    ],
}

# Sample work for the "file" tasks (app/demo/homework_files), by course.
FILE_SAMPLES = {
    "math": ("math-quadratic.jpg", "Фото решения.jpg"),
    "physics": ("physics-circuit.jpg", "Решение задачи.jpg"),
}

# Teacher's comments when they make a decision on the work.
TEACHER_COMMENTS = [
    "Хорошая работа! Обратите внимание на оформление последней задачи.",
    "Молодец, всё по делу.",
    "Эссе слишком короткое — в следующий раз раскройте мысль подробнее.",
]
