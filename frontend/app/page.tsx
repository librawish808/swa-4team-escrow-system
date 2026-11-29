"use client";

import { useState } from "react";
import Link from "next/link";
import { Icon, ServiceShell } from "./_components/service-shell";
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

function Headphones() {
  return <svg viewBox="0 0 140 140" fill="none" aria-hidden="true"><ellipse cx="70" cy="119" rx="38" ry="7" fill="#bcc9b4" opacity=".45" /><path d="M35 77V61a35 35 0 0 1 70 0v16" stroke="#344936" strokeWidth="12" /><path d="M35 61a35 35 0 0 1 70 0" stroke="#768570" strokeWidth="5" /><path d="M39 72V59a31 31 0 0 1 62 0v13" stroke="#b5bca9" strokeWidth="4" /><rect x="24" y="64" width="26" height="43" rx="12" fill="#4f6250" transform="rotate(-9 24 64)" /><rect x="28" y="67" width="16" height="36" rx="8" fill="#8e9b7f" transform="rotate(-9 28 67)" /><rect x="91" y="62" width="26" height="43" rx="12" fill="#4f6250" transform="rotate(9 91 62)" /><rect x="94" y="66" width="16" height="36" rx="8" fill="#8e9b7f" transform="rotate(9 94 66)" /></svg>;
}

function TransactionIllustration() {
  return (
    <div className={styles.heroArt} role="img" aria-label="입금 확인 후 대금을 보관하는 거래 진행 예시">
      <div className={styles.artGrid} /><span className={styles.orbitOne} /><span className={styles.orbitTwo} />
      <svg className={styles.artStar} width="32" height="32" viewBox="0 0 32 32" fill="none" aria-hidden="true"><path d="M16 0v32M0 16h32M5 5l22 22M5 27 27 5" stroke="currentColor" strokeWidth="2.5" /></svg>
      <div className={styles.transactionCard}>
        <div className={styles.cardTop}><span><Icon name="shield" size={18} /> 안전거래</span><span className={styles.exampleLabel}>예시</span></div>
        <div className={styles.product}><div className={styles.productImage}><Headphones /></div><div><small>마음에 들었던 그 물건</small><h3>무선 헤드폰</h3><p>100,000<span>원</span></p></div></div>
        <div className={styles.protected}><span className={styles.protectedIcon}><Icon name="lock" size={18} /></span><div><strong>거래대금 보관 중</strong><p>구매확정 전까지 안전하게</p></div><span className={styles.liveDot} /></div>
        <div className={styles.cardProgress}><span className={styles.finished}><Icon name="check" size={12} /></span><i /><span className={styles.current}>2</span><i /><span>3</span><i /><span>4</span></div>
        <div className={styles.progressLabels}><span>거래 등록</span><strong>입금 확인</strong><span>상품 배송</span><span>거래 완료</span></div>
        <div className={styles.cardFoot}><Icon name="shield" size={13} /> 서로의 약속을 지키는 거래</div>
      </div>
      <div className={styles.floatingNote}><span><Icon name="check" size={20} /></span><div><strong>안심을 더한 거래</strong><p>확인하고, 받을 때까지.</p></div><span className={styles.miniDots}>···</span></div>
      <div className={styles.floatingShield}><Icon name="shield" size={42} /></div>
      <span className={styles.artCaption}>A LITTLE MORE TRUST, A LOT MORE PEACE.</span>
    </div>
  );
}

export default function Home() {
  const [role, setRole] = useState<"buyer" | "seller">("buyer");
  return (
    <ServiceShell active="home">
      <main id="main-content">
        <section className={styles.hero}>
          <div className={styles.heroCopy}>
            <div className={styles.eyebrow}><span /> 사람과 사람 사이, 안심을 잇다</div>
            <h1>물건은 중고여도,<br />믿음은 <span>새것처럼.</span></h1>
            <p className={styles.heroDescription}>보내기 전의 망설임도, 받기 전의 걱정도.<br />입금부터 거래 완료까지, 에스크로와 함께 안심하세요.</p>
            <div className={styles.heroButtons}><Link href="/transactions" className={styles.primaryButton}>안전거래 시작하기</Link><a href="#how-it-works" className={styles.textButton}>어떻게 이용하나요?</a></div>
            <div className={styles.heroFootnote}><Icon name="shield" size={15} /><span>회원·거래 데이터 저장 · 은행·택배는 테스트 연동</span></div>
          </div>
          <TransactionIllustration />
        </section>
        <div className={styles.assuranceStrip}>
          <div><Icon name="lock" size={19} /><span>구매확정으로 진행하는 <strong>대금 지급</strong></span></div>
          <div><Icon name="truck" size={20} /><span>함께 확인하는 <strong>거래 진행 상태</strong></span></div>
          <div><Icon name="refresh" size={19} /><span>발송 전 취소 시 <strong>환불 처리</strong></span></div>
        </div>
        <section className={styles.about} id="about">
          <div className={styles.sectionHeading}><div><span className={styles.kicker}>A SAFER WAY TO TRADE</span><h2>좋은 거래의 기준,<br />서로가 안심하는 것.</h2></div><p>사고파는 즐거움에만 집중할 수 있도록.<br />거래의 중요한 순간마다 함께할게요.</p></div>
          <div className={styles.featureGrid}>
            <article className={styles.featureCard}>
              <div className={`${styles.featureVisual} ${styles.moneyVisual}`}><div className={styles.walletBack} /><div className={styles.walletFront}><span>₩</span><i /><i /></div><span className={styles.smallShield}><Icon name="shield" size={25} /></span></div>
              <span className={styles.featureNumber}>01 / SAFE PAYMENT</span><h3>확인한 다음,<br />거래의 마무리.</h3><p>구매확정을 해야 지급을 요청해요.<br />현재는 테스트 은행으로 처리해요.</p>
            </article>
            <article className={styles.featureCard}>
              <div className={`${styles.featureVisual} ${styles.statusVisual}`}><div><span><Icon name="check" size={12} /></span>입금 확인 완료 <i /></div><div><span><Icon name="truck" size={13} /></span>상품이 오고 있어요 <i /></div><div><span><Icon name="package" size={13} /></span>설레는 거래의 마무리</div></div>
              <span className={styles.featureNumber}>02 / CLEAR PROGRESS</span><h3>지금 어디까지 왔는지,<br />한눈에.</h3><p>입금 확인부터 배송, 지급까지.<br />같은 상태를 함께 확인해요.</p>
            </article>
            <article className={styles.featureCard}>
              <div className={`${styles.featureVisual} ${styles.returnVisual}`}><span className={styles.returnOrbit} /><div className={styles.returnBox}><Icon name="package" size={57} /></div><span className={styles.returnBadge}><Icon name="refresh" size={23} /></span></div>
              <span className={styles.featureNumber}>03 / CLEAR CANCELLATION</span><h3>발송 전 바뀐 마음도,<br />순서에 맞게.</h3><p>운송장 등록 전에는 취소할 수 있고,<br />입금이 확인됐다면 환불을 요청해요.</p>
            </article>
          </div>
        </section>
        <section className={styles.howSection} id="how-it-works">
          <div className={styles.howIntro}><span className={styles.kicker}>SIMPLE FROM START TO FINISH</span><h2>익숙한 거래에,<br />안심 한 단계.</h2><p>어렵지 않아요.<br />순서대로 따라오면 거래가 완성돼요.</p><div className={styles.roleTabs} role="group" aria-label="이용 방법 대상"><button type="button" aria-pressed={role === "buyer"} onClick={() => setRole("buyer")}>구매할 때</button><button type="button" aria-pressed={role === "seller"} onClick={() => setRole("seller")}>판매할 때</button></div><span className={styles.journeyNote}>구매자와 판매자에게 필요한 행동을 단계별로 안내해요.</span></div>
          <ol className={styles.journey} aria-label={`${role === "buyer" ? "구매자" : "판매자"} 이용 방법`}>
            {journeys[role].map(([title, description], index) => <li key={index}><span className={styles.journeyNumber}>0{index + 1}</span><div><h3>{title}</h3><p>{description}</p></div><Icon name={(["link", "wallet", "package", "check"] as const)[index]} size={22} /></li>)}
          </ol>
        </section>
        <section className={styles.faqSection} id="faq">
          <div className={styles.faqIntro}><span className={styles.kicker}>A LITTLE HELP</span><h2>궁금한 점이<br />있으신가요?</h2><p>시작하기 전에, 가볍게 확인해 보세요.</p><span className={styles.helpIllustration}><Icon name="help" size={44} /></span></div>
          <div className={styles.faqList}>{faqs.map(([question, answer]) => <details key={question}><summary>{question}<Icon name="plus" size={18} /></summary><p>{answer}</p></details>)}</div>
        </section>
        <section className={styles.finalCta}><div><span>GOOD THINGS DESERVE A SAFE TRADE.</span><h2>마음에 드는 물건,<br />마음 편한 거래.</h2><p>합의한 상품을 등록하고 구매자를 초대해 보세요.</p></div><Link href="/transactions" className={styles.ctaLight}>거래 등록하러 가기</Link><div className={styles.ctaDecoration} aria-hidden="true"><Icon name="shield" size={170} /></div></section>
      </main>
    </ServiceShell>
  );
}
