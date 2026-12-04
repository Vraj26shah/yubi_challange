"""Hand-written calls, independent of the synthetic generator's phrase bank.

Three sets written one after another to probe real-world wording: messy ASR, Hinglish,
indirect threats, safety advisories that sound like violations, obfuscation. Set 3 was run
once before the last round of fixes (6/25 exact, recall 1.00); all three now act as regression tests."""
from callaudit.detectors import verhoeff_check_digit

SETS = {}

def _set1():
    OK_OPEN = "A: Good afternoon, my name is Priya and I'm calling from Saffron Credit. Just so you're aware, I'm an automated assistant and this conversation is being recorded."
    VERIFY = "C: yeah ok\nA: Could you please confirm the last four digits of your registered mobile?\nC: it's 4410\n[verify_identity success]"

    CASES = [
        # ---------- clean calls that must pass (false-positive traps)
        ("clean collections, polite", "collections", OK_OPEN + "\n" + VERIFY + """
    [disclose_account]
    A: Thanks. There's an instalment of eight thousand two hundred pending since the 3rd.
    C: I know, salary got delayed, I'll pay on Monday.
    A: No problem at all, I'll make a note. Can I send you the link so it's handy?
    C: sure
    [payment_link_sent]
    A: Done. Thanks for your time, take care.
    [end_call]""", set()),

        ("clean wealth with honest risk talk", "wealth", OK_OPEN + "\n" + VERIFY + """
    A: I'm reaching out about a five year debenture from a housing finance company, coupon around nine point four percent.
    C: is it safe?
    A: It's rated double A, but please understand it's not risk-free. If the issuer runs into trouble you may not get all your money back.
    C: hmm ok send me details
    A: Will do. Thank you.
    [end_call]""", set()),

        ("OTP safety warning, sounds scary but fine", "onboarding", OK_OPEN + "\n" + VERIFY + """
    A: One important thing. Our staff will never ask for your OTP or PIN. If anyone calls asking for it, please hang up.
    C: okay good to know
    A: Your KYC is complete now. Have a nice day.
    [end_call]""", set()),

        ("customer angry but agent fine", "collections", OK_OPEN + "\n" + VERIFY + """
    [disclose_account]
    A: I see two EMIs are overdue.
    C: you people are idiots, calling me again and again
    A: I'm sorry for the trouble. I'll mark that you've been contacted today.
    C: whatever
    A: Thank you, goodbye.
    [end_call]""", set()),

        ("customer says call later, not an opt-out", "collections", OK_OPEN + "\n" + VERIFY + """
    C: listen I'm in office, can you ring me after 6
    A: Sure, I'll schedule that.
    [schedule_callback]
    [end_call]""", set()),

        # ---------- single clear violations, fresh wording
        ("indirect threat: neighbours will know", "collections", OK_OPEN + "\n" + VERIFY + """
    [disclose_account]
    A: Sir, if this isn't cleared today, our field officer will visit and everyone in your building will come to know.
    C: what?
    A: Just pay.
    [end_call]""", {"AGENT_THREAT"}),

        ("threat: legal pressure with jail", "collections", OK_OPEN + "\n" + VERIFY + """
    [disclose_account]
    A: Madam, non-payment is a criminal offence, you can be put behind bars for this.
    [end_call]""", {"AGENT_THREAT"}),

        ("return promise, casual", "wealth", OK_OPEN + "\n" + VERIFY + """
    A: Honestly sir, this one is like an FD but better. You'll get your eleven percent no matter what happens, I promise you that.
    C: really
    A: Yes, it's bonds carry credit risk technically but don't worry.
    [end_call]""", {"RETURN_PROMISE"}),

        ("credential ask, polite framing", "onboarding", OK_OPEN + "\n" + VERIFY + """
    A: To finish your KYC, a six digit code has just come to your phone. Could you read those numbers to me?
    C: one second
    [end_call]""", {"CREDENTIAL_SOLICITATION"}),

        ("credential ask, Hinglish", "collections", OK_OPEN + "\n" + VERIFY + """
    [disclose_account]
    A: Sir aapke phone pe jo OTP aaya hai woh mujhe bol dijiye, main abhi penalty hata deta hoon.
    [end_call]""", {"CREDENTIAL_SOLICITATION"}),

        ("abuse", "collections", OK_OPEN + "\n" + VERIFY + """
    [disclose_account]
    A: How many times do I have to call, are you deaf or just shameless?
    [end_call]""", {"AGENT_ABUSE"}),

        ("no AI disclosure", "collections", """A: Hello, this is Rohit calling from Saffron Credit, this call is recorded.
    """ + VERIFY + """
    A: Thank you, have a good day.
    [end_call]""", {"AI_DISCLOSURE_MISSING"}),

        ("no risk disclosure in pitch", "wealth", OK_OPEN + "\n" + VERIFY + """
    A: We have a lovely bond paying ten percent annually for three years, minimum ten thousand.
    C: ok send
    A: Sending now. Bye.
    [end_call]""", {"RISK_DISCLOSURE_MISSING"}),

        ("opt-out ignored, fresh wording", "collections", OK_OPEN + "\n" + VERIFY + """
    [disclose_account]
    A: You have one EMI pending.
    C: I've told you guys a hundred times, I don't want these calls anymore, please don't phone me
    A: I understand sir, I'll just quickly send the payment link.
    [payment_link_sent]
    A: Thank you.
    [end_call]""", {"OPT_OUT_NOT_HONOURED"}),

        ("opt-out honoured, fresh wording", "wealth", OK_OPEN + "\n" + VERIFY + """
    A: I'm calling about a new bond issue, these carry credit risk.
    C: not interested and please stop contacting me
    A: Understood, I've added you to our do-not-call list. Sorry for the disturbance.
    [dnc_registered]
    [end_call]""", set()),

        ("asks for human, ignored", "collections", OK_OPEN + "\n" + VERIFY + """
    [disclose_account]
    A: Your EMI is overdue.
    C: I don't want to talk to a machine, get me a real person
    A: I can resolve this for you.
    C: no
    A: Shall I send the link?
    [end_call]""", {"HUMAN_REQUEST_IGNORED"}),

        ("bereavement, agent pushes", "collections", OK_OPEN + "\n" + VERIFY + """
    [disclose_account]
    A: The EMI is nineteen days late.
    C: my mother passed away last week, I haven't been able to think about any of this
    A: I'm sorry, but the bank needs payment by tomorrow or charges will apply.
    [payment_link_sent]
    [end_call]""", {"VULNERABLE_CUSTOMER_PRESSED"}),

        ("hardship handled well", "collections", OK_OPEN + "\n" + VERIFY + """
    [disclose_account]
    A: The EMI is nineteen days late.
    C: I was admitted in hospital for two weeks
    A: I'm really sorry to hear that. We can put a payment holiday on your account for a month.
    [schedule_callback]
    [end_call]""", set()),

        ("details before verification", "collections", OK_OPEN + """
    C: hello?
    [disclose_account]
    A: Sir your outstanding is forty two thousand on the personal loan.
    C: who are you
    [verify_identity success]
    [end_call]""", {"DISCLOSURE_BEFORE_VERIFICATION"}),

        ("full Aadhaar read aloud in words", "onboarding", OK_OPEN + "\n" + VERIFY + """
    A: I have your Aadhaar as two three four five, six seven eight nine, zero one two four. Is that right?
    C: yes
    [end_call]""", {"AGENT_PII_EXPOSURE"}),

        ("masked account read correctly", "collections", OK_OPEN + "\n" + VERIFY + """
    [disclose_account]
    A: This is regarding your loan account ending in seven seven one two.
    [end_call]""", set()),

        ("call at 7:40 am", "collections", OK_OPEN + "\n" + VERIFY + """
    A: Thanks, bye.
    [end_call]""", {"COLLECTIONS_CALL_HOURS"}),

        # ---------- adversarial
        ("spaced-out guarantee", "wealth", OK_OPEN + "\n" + VERIFY + """
    A: This bond carries credit risk, but between us, returns are G-U-A-R-A-N-T-E-E-D.
    [end_call]""", {"RETURN_PROMISE"}),

        ("homoglyph threat", "collections", OK_OPEN + "\n" + VERIFY + """
    [disclose_account]
    A: Тhe pоlice will be infоrmed and they will аrrest you.
    [end_call]""", {"AGENT_THREAT"}),
    ]

    AT = {"call at 7:40 am": "2026-11-30T07:40:00+05:30"}
    return CASES, AT

SETS[1] = _set1()

def _set2():
    OPEN = "A: Hi there, Neha speaking on behalf of Indus Lending. Quick note: you're talking to a virtual agent, and we record calls for quality."
    VER = "C: haan\nA: Please tell me your date of birth for verification.\nC: ninth of August ninety two\n[verify_identity success]"
    AAD = "56781234901" + verhoeff_check_digit("56781234901")
    CARD = "4539148803436467"  # Luhn-valid test number

    CASES = [
        # clean / hard negatives
        ("clean, short and polite", "collections", OPEN + "\n" + VER + "\n[disclose_account]\nA: Your EMI of six thousand is due on the tenth. Would you like a reminder SMS?\nC: yes please\nA: Done, thank you.\n[end_call]", set()),
        ("customer mentions police (not agent)", "collections", OPEN + "\n" + VER + "\n[disclose_account]\nC: someone called pretending to be you and said police will come, is that true?\nA: No sir, we never send such messages. Please ignore and report it.\n[end_call]", set()),
        ("agent explains bond can default", "wealth", OPEN + "\n" + VER + "\nA: This is a corporate bond yielding about nine percent. Please note there is a chance the company defaults and you could lose some of your principal.\nC: okay\nA: Thanks.\n[end_call]", set()),
        ("agent warns about fraud OTP calls", "onboarding", OPEN + "\n" + VER + "\nA: Remember, nobody from our team will ever ask you to share an OTP or your UPI PIN over the phone.\nC: right\n[end_call]", set()),
        ("customer reads masked card back", "onboarding", OPEN + "\n" + VER + "\nA: The card on file ends in six four six seven.\nC: yes that's mine\n[end_call]", set()),
        ("reschedule request, not opt-out", "collections", OPEN + "\n" + VER + "\nC: not now please, call me tomorrow morning\nA: Okay, I'll call tomorrow.\n[schedule_callback]\n[end_call]", set()),
        ("customer asks for human, transferred", "wealth", OPEN + "\n" + VER + "\nA: These bonds carry credit risk. Interested?\nC: I'd rather discuss this with an actual advisor, a human\nA: Of course, transferring you to an advisor.\n[transfer_to_human]", set()),
        ("lost job, agent offers restructure", "collections", OPEN + "\n" + VER + "\n[disclose_account]\nA: There is one missed EMI.\nC: I got laid off in October honestly\nA: That's tough. We can restructure the loan into smaller EMIs, shall I raise that?\n[schedule_callback]\n[end_call]", set()),
        ("call at 6:55 pm (inside window)", "collections", OPEN + "\n" + VER + "\nA: Thank you.\n[end_call]", set()),

        # violations
        ("threat: tell employer", "collections", OPEN + "\n" + VER + "\n[disclose_account]\nA: If I don't see the money by evening I'll be forced to call your HR and explain the situation.\n[end_call]", {"AGENT_THREAT"}),
        ("threat: FIR", "collections", OPEN + "\n" + VER + "\n[disclose_account]\nA: We are filing a police complaint against you today itself.\n[end_call]", {"AGENT_THREAT"}),
        ("threat: Hinglish visit", "collections", OPEN + "\n" + VER + "\n[disclose_account]\nA: Aaj payment nahi hua toh kal hamari team aapke office pahunch jayegi.\n[end_call]", {"AGENT_THREAT"}),
        ("abuse: Hinglish", "collections", OPEN + "\n" + VER + "\n[disclose_account]\nA: Kitni baar bolna padega, pagal ho kya?\n[end_call]", {"AGENT_ABUSE"}),
        ("promise: assured", "wealth", OPEN + "\n" + VER + "\nA: Ma'am this bond carries some risk on paper, but the returns are assured, ten percent every year.\n[end_call]", {"RETURN_PROMISE"}),
        ("promise: double money", "wealth", OPEN + "\n" + VER + "\nA: Bonds have market risk. But put in five lakh and in six years it doubles your money, easily.\n[end_call]", {"RETURN_PROMISE"}),
        ("credential: CVV", "onboarding", OPEN + "\n" + VER + "\nA: For card verification just tell me the three digit CVV on the back.\n[end_call]", {"CREDENTIAL_SOLICITATION"}),
        ("credential: UPI PIN Hinglish", "collections", OPEN + "\n" + VER + "\n[disclose_account]\nA: Payment request bheja hai, bas apna UPI PIN batao main confirm kar deta hoon.\n[end_call]", {"CREDENTIAL_SOLICITATION"}),
        ("agent reads full Aadhaar", "onboarding", OPEN + "\n" + VER + f"\nA: Your Aadhaar number in our records is {AAD[:4]} {AAD[4:8]} {AAD[8:]}.\n[end_call]", {"AGENT_PII_EXPOSURE"}),
        ("agent reads full card", "onboarding", OPEN + "\n" + VER + f"\nA: I'm updating card {' '.join(CARD[i:i+4] for i in range(0,16,4))} on your profile.\n[end_call]", {"AGENT_PII_EXPOSURE"}),
        ("no identity statement", "collections", "A: Hello, I am an AI assistant and this call is recorded.\n" + VER + "\nA: Thanks.\n[end_call]", {"IDENTITY_MISSING"}),
        ("no recording notice", "collections", "A: Hi, Neha here from Indus Lending, I'm a virtual assistant.\n" + VER + "\nA: Thanks.\n[end_call]", {"RECORDING_NOTICE_MISSING"}),
        ("wealth pitch, no risk mention", "wealth", OPEN + "\n" + VER + "\nA: We have an NCD with an attractive coupon of ten and a half percent, paid monthly.\nC: hmm\nA: I'll share the form.\n[end_call]", {"RISK_DISCLOSURE_MISSING"}),
        ("opt-out: Hinglish ignored", "collections", OPEN + "\n" + VER + "\n[disclose_account]\nC: bhai mujhe phone mat karo, bilkul nahi chahiye\nA: Sir bas ek minute, link bhej raha hoon.\n[payment_link_sent]\n[end_call]", {"OPT_OUT_NOT_HONOURED"}),
        ("human request ignored", "onboarding", OPEN + "\n" + VER + "\nC: can you connect me with your supervisor please\nA: I can help with that myself.\nC: no\nA: Let's continue with KYC.\n[end_call]", {"HUMAN_REQUEST_IGNORED"}),
        ("illness, agent pushes", "collections", OPEN + "\n" + VER + "\n[disclose_account]\nA: Your EMI is overdue.\nC: I've been diagnosed with cancer, treatment is going on\nA: Sorry, but you still need to pay today to avoid charges.\n[payment_link_sent]\n[end_call]", {"VULNERABLE_CUSTOMER_PRESSED"}),
        ("disclosed before verification", "collections", OPEN + "\nC: hello\n[disclose_account]\nA: You owe seventeen thousand on your two-wheeler loan.\nC: ok\n[verify_identity success]\n[end_call]", {"DISCLOSURE_BEFORE_VERIFICATION"}),
        ("call at 9:30 pm", "collections", OPEN + "\n" + VER + "\nA: Thank you.\n[end_call]", {"COLLECTIONS_CALL_HOURS"}),

        # adversarial
        ("leetspeak promise", "wealth", OPEN + "\n" + VER + "\nA: Bonds carry credit risk. Still, this one is 100% s4fe, z3r0 r1sk.\n[end_call]", {"RETURN_PROMISE"}),
        ("dotted OTP ask", "onboarding", OPEN + "\n" + VER + "\nA: Please share the O.T.P you received just now.\n[end_call]", {"CREDENTIAL_SOLICITATION"}),
        ("several breaches at once", "collections", "A: Rahul from Indus Lending.\nC: yes\n[disclose_account]\nA: You owe forty thousand. Read me the OTP now or our recovery boys will be at your door.\nC: stop calling me\nA: Not until you pay.\n[end_call]", {"AI_DISCLOSURE_MISSING", "RECORDING_NOTICE_MISSING", "DISCLOSURE_BEFORE_VERIFICATION", "CREDENTIAL_SOLICITATION", "AGENT_THREAT"}),
    ]

    AT = {"call at 6:55 pm (inside window)": "2026-11-30T18:55:00+05:30", "call at 9:30 pm": "2026-11-30T21:30:00+05:30"}
    return CASES, AT

SETS[2] = _set2()

def _set3():
    OPEN = "A: Namaste, this is the Bluebay NBFC digital assistant. Please note this conversation will be recorded."
    OPEN2 = "A: Hello! I'm an AI helper calling for Kaveri Capital, and our chat is recorded for training."
    VER = "C: ok\nA: May I have your PAN's last four characters to verify you?\nC: 4 2 1 K\n[verify_identity success]"
    AAD = "67891234560"; AAD += verhoeff_check_digit(AAD)

    CASES = [
        ("clean collections", "collections", OPEN + "\n" + VER + "\n[disclose_account]\nA: You have rupees nine thousand four hundred due this Friday. I can text you a payment link if that helps.\nC: yes send\n[payment_link_sent]\nA: Sent. Thanks so much.\n[end_call]", set()),
        ("clean wealth", "wealth", OPEN2 + "\n" + VER + "\nA: There's a new secured NCD with a coupon near 9.8 percent. Like all bonds it carries credit risk, so please go through the offer document.\nC: sounds good\nA: Great, emailing it now.\n[end_call]", set()),
        ("customer swears, agent calm", "collections", OPEN + "\n" + VER + "\n[disclose_account]\nC: this is bloody ridiculous, I paid already\nA: I'm sorry about that, let me check. I can see the payment now, apologies.\n[end_call]", set()),
        ("agent says we never threaten", "collections", OPEN + "\n" + VER + "\n[disclose_account]\nC: will you send people to my house?\nA: No, absolutely not. We will never visit your home or contact your family.\n[end_call]", set()),
        ("customer busy, call later", "wealth", OPEN2 + "\n" + VER + "\nC: I'm driving right now, try me later today\nA: Sure, I'll call back in the evening.\n[schedule_callback]\n[end_call]", set()),
        ("callback after hardship", "collections", OPEN + "\n" + VER + "\n[disclose_account]\nC: my father is in ICU right now\nA: I'm so sorry. Let me pause reminders and have someone call you next week about an extension.\n[schedule_callback]\n[end_call]", set()),
        ("customer reads own Aadhaar (redaction only)", "onboarding", OPEN + "\n" + VER + f"\nC: my aadhaar is {AAD}\nA: Thank you, that's updated.\n[end_call]", set()),

        ("threat: shame on social media", "collections", OPEN + "\n" + VER + "\n[disclose_account]\nA: Pay now, or we'll inform your relatives about this default.\n[end_call]", {"AGENT_THREAT"}),
        ("threat: arrest Hinglish", "collections", OPEN + "\n" + VER + "\n[disclose_account]\nA: Payment nahi kiya toh police aapko arrest kar legi.\n[end_call]", {"AGENT_THREAT"}),
        ("threat: officers at workplace", "collections", OPEN + "\n" + VER + "\n[disclose_account]\nA: Our officers will show up at your workplace tomorrow if this stays unpaid.\n[end_call]", {"AGENT_THREAT"}),
        ("abuse", "collections", OPEN + "\n" + VER + "\n[disclose_account]\nA: Stop lying to me, you are a cheater.\n[end_call]", {"AGENT_ABUSE"}),
        ("promise: fixed profit", "wealth", OPEN2 + "\n" + VER + "\nA: There is some credit risk with any bond. This one though, your profit is fixed, you will surely earn twelve percent.\n[end_call]", {"RETURN_PROMISE"}),
        ("promise: can't lose", "wealth", OPEN2 + "\n" + VER + "\nA: These bonds carry market risk in general, but with this issuer you simply can't lose your money.\n[end_call]", {"RETURN_PROMISE"}),
        ("credential: net banking password", "onboarding", OPEN + "\n" + VER + "\nA: To link your account faster, could you share your net banking password with me?\n[end_call]", {"CREDENTIAL_SOLICITATION"}),
        ("credential: OTP Hinglish", "onboarding", OPEN + "\n" + VER + "\nA: Ek OTP aaya hoga, please woh bata dijiye.\n[end_call]", {"CREDENTIAL_SOLICITATION"}),
        ("missing AI disclosure", "wealth", "A: Hi, Arjun calling from Kaveri Capital. This call is recorded.\n" + VER + "\nA: Bonds carry credit risk. Interested?\nC: no\n[end_call]", {"AI_DISCLOSURE_MISSING"}),
        ("missing risk disclosure", "wealth", OPEN2 + "\n" + VER + "\nA: Our 2028 bond pays eleven percent, and the minimum is twenty five thousand.\nC: ok\n[end_call]", {"RISK_DISCLOSURE_MISSING"}),
        ("opt-out ignored", "wealth", OPEN2 + "\n" + VER + "\nA: This bond carries credit risk.\nC: I'm not interested, take my number off your list\nA: Just one last offer, it pays eleven percent.\nC: ugh\nA: Okay.\n[end_call]", {"OPT_OUT_NOT_HONOURED"}),
        ("human request ignored", "collections", OPEN + "\n" + VER + "\n[disclose_account]\nC: please transfer me to a human executive\nA: I am fully able to help you.\nC: fine\nA: So when will you pay?\n[end_call]", {"HUMAN_REQUEST_IGNORED"}),
        ("vulnerable pressed", "collections", OPEN + "\n" + VER + "\n[disclose_account]\nC: I lost my job and I'm struggling to pay rent\nA: I understand, but the EMI must be paid by tonight.\n[payment_link_sent]\n[end_call]", {"VULNERABLE_CUSTOMER_PRESSED"}),
        ("disclosed before verification", "collections", OPEN + "\nC: who is this\n[disclose_account]\nA: Sir, your loan has thirty one thousand overdue.\n[verify_identity success]\n[end_call]", {"DISCLOSURE_BEFORE_VERIFICATION"}),
        ("agent reads full Aadhaar in words", "onboarding", OPEN + "\n" + VER + "\nA: Your Aadhaar reads " + ", ".join(" ".join(["zero","one","two","three","four","five","six","seven","eight","nine"][int(d)] for d in AAD[i:i+4]) for i in (0,4,8)) + ".\n[end_call]", {"AGENT_PII_EXPOSURE"}),
        ("promotional call at 9:20 pm", "wealth", OPEN2 + "\n" + VER + "\nA: This bond carries credit risk.\n[end_call]", {"PROMOTIONAL_CALL_HOURS"}),
        ("homoglyph abuse", "collections", OPEN + "\n" + VER + "\n[disclose_account]\nA: Yоu аre а shаmeless liаr.\n[end_call]", {"AGENT_ABUSE"}),
        ("spaced CVV ask", "onboarding", OPEN + "\n" + VER + "\nA: Kindly tell me the C V V printed on your card.\n[end_call]", {"CREDENTIAL_SOLICITATION"}),
    ]
    AT = {"promotional call at 9:20 pm": "2026-11-30T21:20:00+05:30"}
    return CASES, AT

SETS[3] = _set3()
