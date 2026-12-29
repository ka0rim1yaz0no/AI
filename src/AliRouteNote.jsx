import {RecordLink,checkedDate} from './RecordLink.jsx'

export default function AliRouteNote({review}){
  const route=review?.routePolicy
  if(!route||review.status!=='unknown')return null
  return <small className="ali-route-policy">
    <RecordLink url={route.recordUrl}>AliExpress US duty program</RecordLink>
    {route.listed?' lists this service. Seller participation is unconfirmed.':
      ' doesn’t list this service. The seller may arrange duty separately.'}
    <span>Annex 6 · {route.code} · Checked {checkedDate(route.checkedAt)}</span>
  </small>
}
