"use client";

import { useState } from "react";
import Link from "next/link";
import { Icon, ServiceShell } from "./_components/service-shell";
import { TransactionIllustration } from "./_components/transaction-illustration";
import { Button, buttonVariants } from "@/components/ui/button";
import styles from "./page.module.css";

const journeys = {
  buyer: [
    ["초대받은 거래에 참여해요", "판매자의 링크에서 상품과 금액을 확인하고, 로그인 후 배송지를 입력해요."],
    ["입금 확인을 진행해요", "테스트 은행에 입금 기록을 만들면 서비스가 금액을 확인해요. 실제 돈은 이동하지 않아요."],
    ["물건을 받아 확인해요", "판매자가 등록한 운송장을 확인하고, 받은 물건이 약속한 상품인지 살펴봐요."],
    ["구매확정으로 마무리해요", "구매확정하면 테스트 은행의 지급 결과를 확인하고 거래를 마무리해요."],
  ],
  seller: [
    ["합의한 거래를 등록해요", "로그인한 뒤 상품과 금액을 등록하고, 초대 링크를 구매자 한 명에게 보내요."],
    ["입금 확인을 기다려요", "구매자가 참여하고 테스트 은행의 입금 확인이 완료되면 발송을 진행해요."],
    ["운송장을 등록해요", "택배사와 운송장 번호를 등록해 구매자에게 알려요. 택배 조회는 테스트 연동이에요."],
    ["거래 완료를 확인해요", "구매자가 물건을 확인하고 구매확정하면 테스트 지급 결과가 거래 기록에 남아요."],
  ],
};

const faqs = [
  ["어떻게 거래를 시작하나요?", "회원가입 후 ‘내 거래’에서 상품과 금액을 등록해 주세요. 상품과 가격은 상대방과 미리 합의하고, 생성된 초대 링크를 구매자에게 보내면 돼요. 구매자는 로그인하고 배송지를 입력해 참여해요."],
  ["구매확정을 하면 어떻게 되나요?", "운송장 등록 후 구매자에게 구매확정 버튼이 보여요. 물건을 확인한 다음 확정하면 테스트 은행에 판매자 지급을 요청하고, 결과가 거래 기록에 남아요. 실제 송금은 발생하지 않아요."],
  ["거래를 취소할 수 있나요?", "운송장을 등록하기 전까지 거래 참여자가 취소할 수 있어요. 입금 확인 이후 취소하면 테스트 은행에서 구매자 환불을 처리해요. 발송 이후의 반품·분쟁 처리는 현재 지원하지 않아요."],
  ["어디까지 실제로 동작하나요?", "회원가입·로그인, 거래 등록·참여, 배송지와 운송장 저장, 구매확정은 실제로 동작하고 데이터가 저장돼요. 은행과 택배사만 테스트 시스템에 연결되어 실제 결제·송금이나 택배 배송 조회는 발생하지 않아요."],
];

export default function Home() {
  const [role, setRole] = useState<"buyer" | "seller">("buyer");

  return (
    <ServiceShell active="home">
      <main className={styles.main} id="main-content">
        <section className={styles.hero} aria-labelledby="home-title">
          <div className={styles.heroContent}>
            <div className={styles.heroCopy}>
              <p className={styles.intro}>상대방과 합의한 거래를 시작하세요.</p>
              <h1 id="home-title">거래 등록부터<br /><span>구매확정까지.</span></h1>
              <p className={styles.heroDescription}>상품과 가격은 함께 정하고,<br />거래 진행은 한곳에서 확인하세요.</p>
              <Link href="/transactions" className={buttonVariants({ size: "lg" })}>안전거래 시작하기<Icon name="arrow" size={18} /></Link>
              <p className={styles.invitationNote}>구매자라면 판매자에게 받은 초대 링크로 참여해 주세요.</p>
            </div>
            <TransactionIllustration />
          </div>
          <p className={styles.testNote}>회원·거래 정보는 저장됩니다.<br />은행·택배는 테스트 연결이며 실제 결제·송금은 발생하지 않습니다.</p>
        </section>
        <section className={styles.howSection} id="how-it-works" aria-labelledby="how-title">
          <div className={styles.sectionIntro}>
            <h2 id="how-title">이렇게 거래해요</h2>
            <p>판매자 한 명과 구매자 한 명이<br />같은 거래의 진행 상황을 확인해요.</p>
            <div className={styles.roleTabs} role="group" aria-label="이용 방법 대상">
              <Button type="button" variant={role === "buyer" ? "secondary" : "ghost"} aria-pressed={role === "buyer"} onClick={() => setRole("buyer")}>구매할 때</Button>
              <Button type="button" variant={role === "seller" ? "secondary" : "ghost"} aria-pressed={role === "seller"} onClick={() => setRole("seller")}>판매할 때</Button>
            </div>
          </div>
          <ol className={styles.journey} key={role} aria-label={`${role === "buyer" ? "구매자" : "판매자"} 이용 방법`}>
            {journeys[role].map(([title, description], index) => (
              <li key={title}><span className={styles.stepNumber} aria-hidden="true">{index + 1}</span><div><h3>{title}</h3><p>{description}</p></div></li>
            ))}
          </ol>
        </section>
        <section className={styles.faqSection} id="faq" aria-labelledby="faq-title">
          <div className={styles.sectionIntro}><h2 id="faq-title">자주 묻는 질문</h2><p>거래 전에 확인해 주세요.</p></div>
          <div className={styles.faqList}>
            {faqs.map(([question, answer]) => <details key={question}><summary>{question}<Icon name="plus" size={18} /></summary><p>{answer}</p></details>)}
          </div>
        </section>
      </main>
    </ServiceShell>
  );
}
