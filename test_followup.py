"""test_followup.py — follow-up question resolution (offline). test_rag.py must have run first (t.sqlite)."""
import os
os.environ["RAG2_FAKE_EMBED"] = "1"
import ask, followup as fu
ask.LOG_PATH = "t_qa_log.jsonl"

def check(n, c):
    print(("OK   " if c else "FAIL ") + n); assert c

H = ["Do iron and magnesium interact?"]
e, i = fu.resolve("what about zinc?", H);        check("EN follow-up: first item + new", e == "Do iron and zinc interact?" and i["pair"] == "iron × zinc")
e, i = fu.resolve("Peki ya çinko?", H);          check("TR follow-up: language kept", e == "iron ve zinc etkileşir mi?" and i)
e, i = fu.resolve("çinko?", ["Demir ve magnezyum etkileşir mi?"]); check("ambiguous short question takes the previous language", i and e.endswith("etkileşir mi?"))
e, i = fu.resolve("Do iron and zinc interact?", H);   check("a full two-ingredient question is not a follow-up", i is None and e == "Do iron and zinc interact?")
e, i = fu.resolve("what about magnesium?", H);   check("ingredient already in the previous pair: not a follow-up", i is None)
e, i = fu.resolve("what about calcium?", H);     check("out-of-scope ingredient: not a follow-up", i is None)
e, i = fu.resolve("what about zinc?", []);       check("no history: not a follow-up", i is None)
e, i = fu.resolve("what about zinc?", ["hello"]);check("no pair in the previous question: not a follow-up", i is None)
e, i = fu.resolve("can you tell me more about how zinc works in the body please", H); check("long question: not a follow-up", i is None)
e, i = fu.resolve("and vitamin D3?", H);        check("resolved with the vitamin D label", i and i["added"] == "vitamin D")
r = fu.answer_with_history("what about zinc?", H, "t.sqlite", "t_chroma", embedding_function=__import__("embed_corpus").get_embedding_function(), use_llm=False)
check("end to end: iron × zinc evidence returned", r["pair"] == "iron × zinc" and r["followup"]["kept"] == "iron" and r["original_question"] == "what about zinc?" and r["counts"]["interaction_reported"]["primary"] >= 1)
r = fu.answer_with_history("Do iron and zinc interact?", H, "t.sqlite", "t_chroma", embedding_function=__import__("embed_corpus").get_embedding_function(), use_llm=False)
check("not a follow-up -> followup=None", r["followup"] is None)
print("follow-up tests passed.")
