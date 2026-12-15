export function SampleFrame({ kind, showLabel = true, label = '原创构图草图，非视频截图' }: { kind: number; label?: string; showLabel?: boolean }) {
  return <svg className="sample-frame" viewBox="0 0 640 360" role="img" aria-label={label}>
    <rect width="640" height="360" fill="#081122" />
    <path d="M0 60h640M0 120h640M0 180h640M0 240h640M0 300h640M80 0v360M160 0v360M240 0v360M320 0v360M400 0v360M480 0v360M560 0v360" stroke="#1c2f4d" opacity=".5" />
    <g fill="none" strokeWidth="2">
      {kind === 0 && <><path d="M60 248H555M80 285L475 82M153 304L520 91" stroke="#62e6ff" /><path d="M235 278L496 127M260 297L520 149" stroke="#b69bff" strokeWidth="8" opacity=".65" /><circle cx="408" cy="126" r="11" stroke="#8dedff" /></>}
      {kind === 1 && <><path d="M89 68h382v232H89zM135 96h290v176H135zM180 124h198v120H180zM217 148h124v72H217z" stroke="#65dfff" /><path d="M89 68l128 80M471 68l-130 80M89 300l128-80M471 300l-130-80" stroke="#5397e4" /><path d="M378 124l145-52v202l-145-30Z" fill="#9671f8" fillOpacity=".22" stroke="#b9a1ff" /><circle cx="280" cy="185" r="13" stroke="#b79aff" /></>}
      {kind === 2 && <><path d="M60 82l276 102M50 128l286 56M45 188l291-4M61 248l275-64M88 300l248-116M150 44l186 140M248 32l88 152M401 48l-65 136M517 87L336 184M568 159l-232 25M535 252l-199-68M428 306l-92-122" stroke="#62e6ff" /><circle cx="336" cy="184" r="34" fill="#122542" stroke="#9deaff" /><circle cx="336" cy="184" r="8" fill="#a5f0ff" /></>}
      {kind === 3 && <><path d="M42 287L426 178M78 63L426 178M42 287H598M426 178L598 287" stroke="#5c91b5" /><path d="M432 82h78v175h-78z" fill="#6fe1ed" fillOpacity=".09" stroke="#80dcea" /><path d="M98 222l327-43" stroke="#a899ed" strokeWidth="3" /><circle cx="466" cy="148" r="20" stroke="#b9edf5" /><path d="M451 170v55m30-55v55" stroke="#b9edf5" /></>}
      {kind === 4 && <><path d="M34 65h252v226H34zM354 65h252v226H354z" stroke="#588ca9" /><path d="M70 248l144-125 50 125M400 248l111-125 71 125" stroke="#8de2ec" strokeWidth="3" /><circle cx="214" cy="123" r="17" stroke="#b9a5ed" /><circle cx="511" cy="123" r="17" stroke="#b9a5ed" /><path d="M286 123h68m-14-8 14 8-14 8" stroke="#b9a5ed" /></>}
      {kind === 5 && <><path d="M55 95h47v165H55zM115 95h47v165h-47zM175 95h65v165h-65zM253 95h99v165h-99zM365 95h220v165H365z" stroke="#85d5e5" /><path d="M55 293h530M55 283v20m530-20v20" stroke="#637d9d" /><path d="M70 177h17m43 0h17m42 0h37m41 0h72m41 0h189" stroke="#b6a2ec" strokeWidth="3" /></>}
    </g>
    {showLabel && <text x="24" y="337" fill="#94a9c6" fontSize="12" letterSpacing="2">FRAMETRACE / CONCEPT FRAME</text>}
  </svg>;
}
